import asyncio
import time

from auth.tenant import current_tenant_user_id
from bot.listener_catchup import (
    MAX_AUTO_CATCHUP_ITEMS,
    build_listener_catchup_plan,
    get_message_text,
)
from bot.logger import logger
from bot.runtime_queue import runtime_queue_state
from bot.sender import cleanup_prepared, prepare_album, prepare_single_message
from utils.redaction import redact_sensitive_text


_active_catchup_tasks = {}


def is_listener_catchup_running(task_id):
    worker = _active_catchup_tasks.get((current_tenant_user_id(), int(task_id)))
    return bool(worker and not worker.done())


def start_listener_catchup_background(task, *, force, limit, queue_item_id, interval_seconds=60, selected_items=None):
    task_id = int(task.id)
    owner = current_tenant_user_id()
    if owner is not None and getattr(task, "owner_user_id", None) != owner:
        raise PermissionError("不能为其他用户补齐任务")
    key = (owner, task_id)
    if is_listener_catchup_running(task_id):
        return None

    worker = asyncio.create_task(
        run_listener_catchup_background(
            task,
            selected_items=selected_items,
            force=force,
            limit=limit,
            queue_item_id=queue_item_id,
            interval_seconds=interval_seconds,
        )
    )
    _active_catchup_tasks[key] = worker

    def clear_worker(completed):
        if _active_catchup_tasks.get(key) is completed:
            _active_catchup_tasks.pop(key, None)

    worker.add_done_callback(clear_worker)
    return worker


def update_catchup_progress(
    queue_item_id,
    *,
    status="running",
    reason="正在执行监听补齐",
    total_count=0,
    processed_count=0,
    sent_count=0,
    skipped_count=0,
    failed_count=0,
):
    if not queue_item_id:
        return

    runtime_queue_state.update_waiting(
        queue_item_id,
        status=status,
        reason=reason,
        total_count=total_count,
        processed_count=processed_count,
        sent_count=sent_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        progress_text=f"{processed_count}/{total_count}",
    )


async def catchup_latest_listener_message(
    task,
    force=True,
    limit=MAX_AUTO_CATCHUP_ITEMS,
    queue_item_id=None,
    interval_seconds=60,
    selected_items=None,
):
    if selected_items is None:
        plan = await build_listener_catchup_plan(task, limit=limit or MAX_AUTO_CATCHUP_ITEMS)
    else:
        plan = {"ok": True, "_pending_items": selected_items}

    if not plan.get("ok"):
        safe_plan_message = redact_sensitive_text(
            plan.get("message") or "补齐计划生成失败"
        )
        plan["message"] = safe_plan_message
        if queue_item_id:
            runtime_queue_state.finish(
                queue_item_id,
                success=False,
                error=safe_plan_message,
            )
        return plan

    content_items = plan.get("_pending_items") or []
    total_count = len(content_items)
    update_catchup_progress(
        queue_item_id,
        total_count=total_count,
        reason="补齐计划已生成，准备逐条处理",
    )

    if not content_items:
        if queue_item_id:
            runtime_queue_state.finish(queue_item_id, success=True)
        return {
            "ok": True,
            "message": plan.get("message") or "未检测到需要补齐的内容",
            "has_more": bool(plan.get("has_more")),
            "next_cursor": plan.get("next_cursor", ""),
            "requested": limit,
            "processed": 0,
            "sent_count": 0,
            "failed_count": 0,
            "skipped_count": 0,
            "targets": plan.get("targets", []),
            "results": [],
        }

    from bot.handlers import send_prepared_to_tasks

    requested_limit = max(min(int(limit or MAX_AUTO_CATCHUP_ITEMS), MAX_AUTO_CATCHUP_ITEMS), 1)
    sent_count = 0
    failed_count = 0
    skipped_count = 0
    results = []
    force_send = False
    next_content_at = 0

    for index, item in enumerate(content_items, start=1):
        # Wait outside the global send queue so other tasks remain free to send.
        remaining = max(next_content_at - time.monotonic(), 0)
        if remaining > 0:
            update_catchup_progress(
                queue_item_id, status="waiting",
                reason=f"内容间隔等待：每条间隔 {interval_seconds} 秒",
                total_count=total_count, processed_count=index - 1,
                sent_count=sent_count, skipped_count=skipped_count,
                failed_count=failed_count,
            )
            if queue_item_id:
                runtime_queue_state.update_waiting(
                    queue_item_id, estimated_send_remaining_seconds=remaining,
                )
            await asyncio.sleep(remaining)
        if queue_item_id:
            runtime_queue_state.update_waiting(
                queue_item_id, status="running", reason="正在处理下一条补齐内容",
                estimated_send_remaining_seconds=None, estimated_send_at="",
                _estimated_send_monotonic=None,
            )
        messages = item["_messages"]
        source_message_id = item["source_message_id"]
        grouped_id = item["_grouped_id"]
        needed_targets = item["targets"]
        prepared = None
        raw_text = ""

        for message in messages:
            text = get_message_text(message)
            if text:
                raw_text = text
                break

        try:
            if grouped_id and len(messages) > 1:
                prepared = await prepare_album(messages, raw_text)
                source_payload = messages
            else:
                prepared = await prepare_single_message(messages[-1], raw_text)
                source_payload = messages[-1]

            if not prepared or not prepared.get("ok"):
                failed_count += 1
                results.append({
                    "source_message_id": source_message_id,
                    "grouped_id": str(grouped_id) if grouped_id else None,
                    "targets": needed_targets,
                    "ok": False,
                    "message": "内容准备失败，未发送",
                })
                continue

            prepared["_raw_text"] = raw_text
            prepared["_source_payload"] = source_payload

            failures = []
            sent = await send_prepared_to_tasks(
                prepared=prepared,
                tasks=[task],
                allowed_targets=needed_targets,
                failed_targets=failures,
                source_message_id=source_message_id,
                grouped_id=grouped_id,
                force=force_send,
                queue_source_type="listener_catchup",
                queue_reason="监听补齐等待全局限流",
            )

            if sent:
                next_content_at = time.monotonic() + interval_seconds
            if failures:
                failed_count += 1
            elif sent:
                sent_count += 1
            else:
                skipped_count += 1

            results.append({
                "source_message_id": source_message_id,
                "grouped_id": str(grouped_id) if grouped_id else None,
                "targets": needed_targets,
                "ok": bool(sent) and not failures,
                "failed_targets": failures,
                "message": "发送失败：" + "、".join(failures) if failures else (
                    "已补齐发送" if sent else "已跳过，内容被过滤、目标停用或已发送"
                ),
            })

        except Exception as e:
            failed_count += 1
            safe_error = redact_sensitive_text(e)
            logger.exception(
                f"listener catchup failed | task_id={task.id} | "
                f"source_message_id={source_message_id} | {safe_error}"
            )
            results.append({
                "source_message_id": source_message_id,
                "grouped_id": str(grouped_id) if grouped_id else None,
                "targets": needed_targets,
                "ok": False,
                "message": f"补齐失败：{safe_error}",
            })

        finally:
            if prepared:
                cleanup_prepared(prepared)
            update_catchup_progress(
                queue_item_id,
                total_count=total_count,
                processed_count=index,
                sent_count=sent_count,
                skipped_count=skipped_count,
                failed_count=failed_count,
                reason=(
                    f"补齐处理中：成功 {sent_count}，"
                    f"跳过 {skipped_count}，失败 {failed_count}"
                ),
            )

    result = {
        "ok": failed_count == 0,
        "message": (
            f"补齐完成：成功 {sent_count} 条，未发送 {skipped_count} 条"
            if failed_count == 0
            else f"补齐完成：成功 {sent_count} 条，未发送 {skipped_count} 条，失败 {failed_count} 条"
        ),
        "requested": requested_limit,
        "interval_seconds": interval_seconds,
        "processed": len(content_items),
        "sent_count": sent_count,
        "failed_count": failed_count,
        "skipped_count": skipped_count,
        "force": force_send,
        "targets": plan.get("targets", []),
        "results": results,
    }
    if queue_item_id:
        runtime_queue_state.finish(
            queue_item_id,
            success=result["ok"],
            error="" if result["ok"] else result["message"],
        )
    return result


async def run_listener_catchup_background(task, *, force, limit, queue_item_id, interval_seconds=60, selected_items=None):
    try:
        return await catchup_latest_listener_message(
            task,
            selected_items=selected_items,
            force=force,
            limit=limit,
            queue_item_id=queue_item_id,
            interval_seconds=interval_seconds,
        )
    except asyncio.CancelledError:
        runtime_queue_state.cancel(queue_item_id, "补齐任务被取消")
        raise
    except BaseException as exc:
        safe_error = redact_sensitive_text(exc)
        runtime_queue_state.finish(
            queue_item_id,
            success=False,
            error=safe_error,
        )
        logger.exception(
            "监听补齐后台任务异常 | "
            f"task_id={task.id} | queue_item_id={queue_item_id} | error={safe_error}"
        )
        return {
            "ok": False,
            "message": f"补齐任务异常：{safe_error}",
        }
