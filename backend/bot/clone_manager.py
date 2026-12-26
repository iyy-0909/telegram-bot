import asyncio
from typing import Dict

from bot.cloner import clone_task, get_clone_message_range
from bot.clone_send_events import pending_delivery_message
from bot.logger import logger
from auth.runtime_access import get_owner_runtime_access
from auth.tenant import bind_tenant, reset_tenant
from db.crud_clone import (
    get_all_clone_tasks,
    get_clone_task,
    update_clone_task,
)
from utils.redaction import redact_sensitive_text


class CloneWorkerManager:
    """
    克隆任务 Worker 管理器

    重点：
    stop 使用软停止，不直接 cancel worker。
    避免在“发送成功但未写 sent_messages / 未更新 last_message_id”时被打断。
    """

    def __init__(self):
        self.workers: Dict[int, asyncio.Task] = {}
        self.stop_events: Dict[int, asyncio.Event] = {}

    def is_running(self, task_id: int) -> bool:
        worker = self.workers.get(task_id)
        return bool(worker and not worker.done())

    def _start_error(self, task):
        if not getattr(task, "enabled", True):
            return "任务已停用，请先启用后再启动"
        try:
            get_clone_message_range(task)
        except ValueError as exc:
            return f"克隆范围无效，请核对源频道及起止链接。{redact_sensitive_text(exc)}"
        return pending_delivery_message(task)

    @staticmethod
    def _mark_running(task_id):
        # The editor may disable a task after our first read. The storage
        # layer checks the transition again while holding the write lock.
        try:
            task = update_clone_task(task_id, {"status": "running"})
        except ValueError as exc:
            return None, {"ok": False, "message": redact_sensitive_text(exc), "task_id": task_id}
        if not task:
            return None, {"ok": False, "message": "clone task not found", "task_id": task_id}
        return task, None

    async def start(self, task_id: int, *, restoring=False):
        task = get_clone_task(task_id)

        if not task:
            return {
                "ok": False,
                "message": "clone task not found",
                "task_id": task_id,
            }

        access = get_owner_runtime_access(
            getattr(task, "owner_user_id", None),
            "clone_tasks",
        )
        if not access.allowed:
            update_clone_task(task_id, {"status": "stopped"})
            logger.warning(
                "clone worker blocked by runtime access | "
                f"task_id={task_id} | reason={access.reason}"
            )
            return {
                "ok": False,
                "message": access.message,
                "reason": access.reason,
                "task_id": task_id,
            }

        if self.is_running(task_id):
            return {
                "ok": False,
                "message": "clone task already running",
                "task_id": task_id,
            }

        error = self._start_error(task)
        if error:
            if restoring:
                update_clone_task(task_id, {"status": "error"})
            return {"ok": False, "message": error, "task_id": task_id}

        task, rejected = self._mark_running(task_id)
        if rejected:
            return rejected

        from bot.handlers import reload_handlers
        from db.crud_listener import sync_clone_task_to_listener_tasks

        listener_sync = sync_clone_task_to_listener_tasks(task)
        if listener_sync.get("suspended"):
            reload_handlers()
            logger.info(
                "克隆启动，关联监听已暂停 | "
                f"task_id={task_id} | listener_sync={listener_sync}"
            )

        stop_event = asyncio.Event()
        self.stop_events[task_id] = stop_event
        worker = asyncio.create_task(
            self._run(task_id, stop_event, restoring=restoring)
        )

        self.workers[task_id] = worker

        logger.info(f"clone worker started | task_id={task_id}")

        return {
            "ok": True,
            "message": "clone started",
            "task_id": task_id,
        }

    async def restore_running_tasks(self):
        """Restore clone workers that were running before the service stopped."""
        tasks = get_all_clone_tasks()
        running_tasks = [
            task
            for task in tasks
            if task.status == "running" and task.enabled is not False
        ]
        disabled_running_ids = [
            task.id
            for task in tasks
            if task.status == "running" and task.enabled is False
        ]
        restored_task_ids = []
        failed = []

        for task in running_tasks:
            try:
                result = await self.start(task.id, restoring=True)
            except Exception as exc:
                safe_error = redact_sensitive_text(exc)
                logger.exception(
                    "clone worker restore failed | "
                    f"task_id={task.id} | error={safe_error}"
                )
                failed.append({
                    "task_id": task.id,
                    "message": safe_error,
                })
                continue

            if result.get("ok"):
                restored_task_ids.append(task.id)
                continue

            failed.append({
                "task_id": task.id,
                "message": result.get("message") or "restore failed",
            })

        summary = {
            "found": len(running_tasks),
            "restored": len(restored_task_ids),
            "restored_task_ids": restored_task_ids,
            "disabled_running_task_ids": disabled_running_ids,
            "failed": failed,
        }
        logger.info(f"clone worker startup restore completed | {summary}")
        return summary

    async def _run(self, task_id: int, stop_event: asyncio.Event, *, restoring=False):
        tenant_tokens = None
        try:
            task = get_clone_task(task_id)

            if not task:
                logger.error(f"clone worker task not found | task_id={task_id}")
                return

            tenant_tokens = bind_tenant(
                getattr(task, "owner_user_id", None),
                is_admin=False,
            )
            await clone_task(task, stop_event=stop_event, restoring=restoring)

        except asyncio.CancelledError:
            # 服务正常退出时 asyncio 会取消未完成的 worker。此时保留
            # running 状态，下一次启动才能从 last_message_id 自动续传。
            # 用户主动停止会先设置 stop_event，并已将状态保存为 stopped。
            logger.warning(
                "clone worker interrupted by service shutdown | "
                f"task_id={task_id} | preserve_running={not stop_event.is_set()}"
            )
            raise

        except Exception as e:
            safe_error = redact_sensitive_text(e)
            logger.exception(
                f"clone worker error | task_id={task_id} | {safe_error}"
            )
            update_clone_task(task_id, {"status": "error"})

        finally:
            if stop_event.is_set():
                update_clone_task(task_id, {"status": "stopped"})

            self.workers.pop(task_id, None)
            self.stop_events.pop(task_id, None)

            if tenant_tokens is not None:
                reset_tenant(tenant_tokens)

            logger.info(f"clone worker cleared | task_id={task_id}")

    def pause(self, task_id: int):
        """
        暂停任务。

        pause 也是软暂停：
        只改数据库状态，cloner.py 在安全检查点退出。
        """
        task = update_clone_task(task_id, {"status": "paused"})

        if not task:
            return {
                "ok": False,
                "message": "clone task not found",
                "task_id": task_id,
            }

        pending = self.is_running(task_id) and bool(pending_delivery_message(task))
        return {
            "ok": True,
            "message": "已暂停，正在等待在途请求回执" if pending else "已暂停",
            "in_flight": pending,
            "task_id": task_id,
        }

    async def resume(self, task_id: int):
        task = get_clone_task(task_id)

        if not task:
            return {
                "ok": False,
                "message": "clone task not found",
                "task_id": task_id,
            }

        access = get_owner_runtime_access(
            getattr(task, "owner_user_id", None),
            "clone_tasks",
        )
        if not access.allowed:
            stop_event = self.stop_events.get(task_id)
            if stop_event:
                stop_event.set()
            update_clone_task(task_id, {"status": "stopped"})
            return {
                "ok": False,
                "message": access.message,
                "reason": access.reason,
                "task_id": task_id,
            }

        if self.is_running(task_id):
            if self.stop_events.get(task_id) and self.stop_events[task_id].is_set():
                return {"ok": False, "task_id": task_id, "message": "任务正在停止，请稍后启动"}
            error = self._start_error(task)
            if error:
                return {"ok": False, "message": error, "task_id": task_id}
            _, rejected = self._mark_running(task_id)
            if rejected:
                return rejected

            return {
                "ok": True,
                "message": "clone already running",
                "task_id": task_id,
            }

        return await self.start(task_id)

    async def stop(self, task_id: int):
        """
        停止任务。

        这里不要 worker.cancel()。
        只设置 stop_event，让 cloner.py 当前消息完整处理完后退出。
        """
        stop_event = self.stop_events.get(task_id)

        if stop_event:
            stop_event.set()

        task = update_clone_task(task_id, {"status": "stopped"})

        logger.warning(
            f"clone worker soft stop requested | task_id={task_id}"
        )

        pending = bool(task and self.is_running(task_id) and pending_delivery_message(task))
        return {
            "ok": True,
            "message": "已停止，正在等待在途请求回执" if pending else "已停止",
            "in_flight": pending,
            "task_id": task_id,
        }

    def snapshot(self):
        running_task_ids = [
            task_id
            for task_id, worker in self.workers.items()
            if not worker.done()
        ]

        return {
            "running_task_ids": running_task_ids,
            "total_running": len(running_task_ids),
        }


clone_manager = CloneWorkerManager()
