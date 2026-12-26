"""Send alarms once per occurrence. A lost receipt is never a reason to resend."""
import asyncio
from bisect import insort
from collections import Counter
from datetime import datetime, timedelta
from typing import NamedTuple

from sqlalchemy import String, and_, cast, func, or_

from auth.runtime_access import get_owner_runtime_access
from auth.tenant import tenant_scope
from bot.bot_sender import BotApiNetworkError, bot_send_single_file, bot_send_text
from bot.scheduled_video import video_path
from bot.logger import logger
from bot.worker_health import scheduler_heartbeat
from db.crud_scheduled_tasks import (
    AllTargetsDisabled, BEIJING, repeat_period, resolve_target, validate_clone, verify_delivery_binding, window_length,
)
from db.crud_users import lock_access_changes
from db.database import SessionLocal
from db.models import ScheduledTask
from utils.redaction import redact_sensitive_text


STALE_AFTER = timedelta(minutes=10)
UNCERTAIN = "未收到确认，可能已发送。请核对频道，系统不会重复发送本次消息。"
MAX_IN_FLIGHT = 8
MAX_LONG_RUNNING = MAX_IN_FLIGHT - 1


class _Job(NamedTuple):
    owner: int
    task_id: int
    long_running: bool


def _current_slot(task, now):
    slot = task.next_run_at
    period = repeat_period(task.repeat, task.interval_minutes)
    if period:
        slot += ((now - slot) // period) * period
    return slot, period


def _dispatch_plan(now=None, *, active=(), limit=MAX_IN_FLIGHT, owner_turns=None):
    """Keep one slot for ordinary notifications. All eight can carry text."""
    limit = min(limit, MAX_IN_FLIGHT - len(active))
    if limit <= 0:
        return []
    now = now or datetime.utcnow()
    long_slots = MAX_LONG_RUNNING - sum(job.long_running for job in active)
    running = {job.task_id for job in active}
    loads = Counter(job.owner for job in active)
    queues = {}

    # Fetch scheduling metadata only. ORM JSON may store None as SQL NULL or
    # the JSON literal null. Never load post bodies or sender identities here.
    long_job = or_(*(
        func.coalesce(cast(column, String), "null") != "null"
        for column in (ScheduledTask.clone_config, ScheduledTask.video)
    ))
    with SessionLocal() as db:
        rows = db.query(
            ScheduledTask.owner_user_id, ScheduledTask.id, ScheduledTask.status,
            ScheduledTask.repeat, ScheduledTask.interval_minutes, ScheduledTask.next_run_at,
            ScheduledTask.send_time, ScheduledTask.end_time, long_job.label("long_running"),
        ).filter(or_(
            and_(ScheduledTask.status == "pending", ScheduledTask.next_run_at <= now),
            and_(ScheduledTask.status == "sending", ScheduledTask.claimed_at <= now - STALE_AFTER,
                 ScheduledTask.updated_at <= now - STALE_AFTER),
        )).yield_per(128)
        for row in rows:
            if row.id in running or not row.next_run_at:
                continue
            try:
                slot, period = _current_slot(row, now)
                window = window_length(row)
                deadline = slot + (min(period, window) if period else window)
            except (ValueError, OverflowError):
                # A malformed legacy row must not hide the other owners' posts.
                deadline = row.next_run_at
            cleanup = row.status == "sending" or deadline <= now
            heavy = row.long_running and not cleanup
            if heavy and long_slots <= 0:
                continue
            # Keep only the earliest candidates for each owner and lane. A
            # prefix of the global queue could consist entirely of one video batch.
            queue = queues.setdefault((row.owner_user_id, heavy), [])
            insort(queue, (cleanup, deadline, row.next_run_at, row.id))
            if len(queue) > limit:
                queue.pop()

    # Keep the last turn across wake-ups: with seven long posts running, each
    # scan can see a single free slot and no record of the previous short job.
    if owner_turns is None:
        owner_turns = {}
    waiting = {owner for owner, _ in queues}
    for owner in set(owner_turns) - waiting:
        del owner_turns[owner]
    turn = max(owner_turns.values(), default=0)
    result = []
    while queues and len(result) < limit:
        # Prefer a live window over bookkeeping. Equal deadlines rotate among
        # owners, with the longest wait first within each owner's queue.
        candidates = (
            (cleanup, deadline, owner_turns.get(owner, 0), loads[owner], due, task_id, owner, heavy)
            for (owner, heavy), queue in queues.items() if not heavy or long_slots > 0
            for cleanup, deadline, due, task_id in queue[:1]
        )
        best = min(candidates, default=None)
        if not best:
            break
        task_id, owner, heavy = best[-3:]
        result.append(_Job(owner, task_id, heavy))
        if not best[0]:
            turn += 1
            owner_turns[owner] = turn
        loads[owner] += 1
        long_slots -= heavy
        if len(queues[owner, heavy]) == 1:
            del queues[owner, heavy]
        else:
            queues[owner, heavy].pop(0)
    return result


def due_tasks(now=None, limit=MAX_IN_FLIGHT):
    return [(job.owner, job.task_id) for job in _dispatch_plan(now, limit=limit)]


def _record(db, task, now, status, error="", message_id=None, *, pause=False, media_result="", all_disabled=False):
    period = repeat_period(task.repeat, task.interval_minutes)
    following = None
    state = "completed" if status in {"sent", "filtered"} else status
    if period:
        # Preserve the original grid even when a clone spans several intervals.
        # A stale claim also skips all slots up to recovery, without replay.
        anchor = task.next_run_at
        elapsed = max(0, (now - anchor) // period)
        latest = anchor + elapsed * period
        if pause or latest > datetime.max - period - BEIJING:
            state = "paused"
        else:
            state = "pending"
            following = latest + period
    # Keep the per-run diagnostic out of the user-editable clone settings.
    extra = {}
    if task.clone_config:
        config = dict(task.clone_config)
        if all_disabled:
            config["last_target_results"] = [
                {"position": position, "target": target, "status": "disabled",
                 "reason": "频道已停用，本次跳过", "message_id": None}
                for position, target in enumerate(config["targets"], 1)
            ]
        elif task.status != "sending":
            config.pop("last_target_results", None)
        results = config.get("last_target_results", [])
        confirmed = [row for row in results if row["status"] == "sent"]
        skipped = [f'目标 {row["position"]}（{row["target"]}）'
                   for row in results if row["status"] == "disabled"]
        if confirmed and not message_id:
            # A later target timed out, or the process exited after a receipt.
            message_id = confirmed[-1]["message_id"]
        if skipped:
            if not error:
                error = f'已确认 {len(confirmed)}/{len(config["targets"])} 个频道。本次不会补发。'
            error += "、".join(skipped[:8]) + "已停用，已跳过。"
            if len(skipped) > 8:
                error += f"本次共跳过 {len(skipped)} 个停用目标。"
        config.pop("last_media_result", None)
        if media_result:
            config["last_media_result"] = redact_sensitive_text(media_result)[:500]
        extra["clone_config"] = config
    # A disappeared/foreign channel must not prevent marking the task failed.
    db.query(ScheduledTask).filter_by(
        id=task.id, owner_user_id=task.owner_user_id, status=task.status,
        next_run_at=task.next_run_at, claimed_at=task.claimed_at,
    ).update({
        "status": state, "claimed_at": None, "last_run_at": now,
        "last_status": status, "last_error": redact_sensitive_text(error)[:500],
        "last_message_id": message_id,
        "next_run_at": following, **extra,
    }, synchronize_session=False)


def _claim(owner, task_id, now, *, allow_long=True):
    # Share SQLite's short write lock with edit, pause and delete. Commit the
    # claim before contacting Telegram and never hold a DB lock over the network.
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        now = now or datetime.utcnow()
        task = db.query(ScheduledTask).filter_by(id=task_id, owner_user_id=owner).with_for_update().first()
        if not task or not task.next_run_at or task.next_run_at > now:
            return None
        if (task.status == "sending" and task.claimed_at and
                max(task.claimed_at, task.updated_at) <= now - STALE_AFTER):
            _record(db, task, now, "failed", UNCERTAIN)
            return None
        if task.status != "pending":
            return None

        # Only the most recent occurrence can be eligible after downtime.
        slot, _ = _current_slot(task, now)
        if now - slot >= window_length(task):
            _record(db, task, now, "missed", "已超过本次发送时段，未补发")
            return None
        # The owner may have attached a video after the scan. Leave the task
        # pending for the next scan instead of spending the reserved text slot.
        if not allow_long and (task.clone_config or task.video is not None):
            return None

        access = get_owner_runtime_access(owner, "scheduled_tasks", now=now, db=db)
        if not access.allowed:
            _record(db, task, now, "failed", access.message, pause=True)
            return None
        try:
            if task.clone_config:
                if task.video is not None:
                    raise ValueError("单条克隆不能附带定时视频，请重新编辑")
                selected, _ = validate_clone(db, task, now)
                _, bot, target = selected[0]
                task.clone_config = {**task.clone_config, "last_target_results": []}
            else:
                _, bot, target = resolve_target(db, owner, task.my_channel_id, task.target_channel)
                verify_delivery_binding(db, task)
        except ValueError as exc:
            _record(db, task, now, "failed", str(exc), pause=True, all_disabled=isinstance(exc, AllTargetsDisabled))
            return None
        task.status = "sending"
        task.claimed_at = now
        task.updated_at = now
        task.next_run_at = slot
        markup = {"inline_keyboard": [[button] for button in task.buttons]} if task.buttons else None
        return (now, bot.token, target, task.content, task.content_is_html, markup,
                task.my_channel_id, task.clone_config, task.video)


def _renew_claim(owner, task_id, claimed_at, now=None):
    # Keep the original occurrence ID stable for current_bot and _finish.
    with SessionLocal.begin() as db:
        return db.query(ScheduledTask).filter_by(
            id=task_id, owner_user_id=owner, status="sending", claimed_at=claimed_at,
        ).update({"updated_at": now or datetime.utcnow()}, synchronize_session=False)


async def _heartbeat(owner, task_id, claimed_at):
    while True:
        await asyncio.sleep(STALE_AFTER.total_seconds() / 3)
        try:
            if not await asyncio.to_thread(_renew_claim, owner, task_id, claimed_at):
                return
        except Exception as exc:
            logger.warning(f"单条克隆续期失败 | task_id={task_id} | error={redact_sensitive_text(exc)}")


def _finish(owner, task_id, claimed_at, now, message_id, error, filtered=False, media_result="", *, all_disabled=False):
    with SessionLocal.begin() as db:
        task = db.query(ScheduledTask).filter_by(
            id=task_id, owner_user_id=owner, status="sending", claimed_at=claimed_at,
        ).first()
        if task:
            status = "failed" if error else "filtered" if filtered else "sent"
            _record(db, task, now or datetime.utcnow(), status, error, message_id,
                    media_result=media_result, pause=all_disabled, all_disabled=all_disabled)


async def dispatch_task(owner, task_id, *, now=None, allow_long=True):
    with tenant_scope(owner):
        delivery = await asyncio.to_thread(_claim, owner, task_id, now, allow_long=allow_long)
        if not delivery:
            return
        claimed_at, token, target, content, content_is_html, markup, channel_id, clone, video = delivery
        if clone:
            from bot.scheduled_clone import CloneError, deliver

            filtered, message_id, error, media_result = False, None, "", ""
            all_disabled = False
            heartbeat = asyncio.create_task(_heartbeat(owner, task_id, claimed_at))
            try:
                async with asyncio.timeout(STALE_AFTER.total_seconds() - 5) as watchdog:
                    message_id, error, filtered, media_result = await deliver(
                        owner, task_id, claimed_at, channel_id, clone, markup, watchdog=watchdog,
                    )
            except AllTargetsDisabled as exc:
                all_disabled = True
                error = str(exc)
            except CloneError as exc:
                error = str(exc)
            except asyncio.TimeoutError:
                error = UNCERTAIN
            except Exception:
                error = "克隆处理异常，请核对频道，本次不会自动重发"
            finally:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
            await asyncio.to_thread(_finish, owner, task_id, claimed_at, now, message_id, error,
                                    filtered, media_result, all_disabled=all_disabled)
            return
        error, message_id = "", None
        try:
            mode = "HTML" if content_is_html else None
            if video is not None:
                # One request carries both the video and caption. A missing file
                # or uncertain receipt must never fall back to sending the text.
                path = await asyncio.to_thread(video_path, owner, video)
                response = await bot_send_single_file(
                    token, target, str(path), caption=content, parse_mode=mode, reply_markup=markup,
                )
            else:
                response = await bot_send_text(token, target, content, reply_markup=markup, parse_mode=mode)
            result = response.get("result") if isinstance(response, dict) else None
            if isinstance(result, dict):
                message_id = result.get("message_id")
            if not message_id:
                error = UNCERTAIN
        except BotApiNetworkError:
            error = UNCERTAIN
        except OSError:
            error = "视频附件读取失败，请检查附件并核对频道" if video is not None else UNCERTAIN
        except Exception as exc:
            error = redact_sensitive_text(str(exc).replace(token, "<hidden>"))[:500] or "发送失败，请检查频道和 Bot 权限"
        await asyncio.to_thread(_finish, owner, task_id, claimed_at, now, message_id, error)


async def _run_one(job):
    try:
        await dispatch_task(job.owner, job.task_id, allow_long=job.long_running)
    except Exception as exc:
        scheduler_heartbeat.job_failed()
        logger.error("定时任务处理异常 | task_id=%s | error=%s", job.task_id, redact_sensitive_text(exc))
        await asyncio.sleep(3)


async def scheduled_task_worker():
    with scheduler_heartbeat.running():
        await _schedule_loop()


async def _schedule_loop():
    running = {}
    owner_turns = {}
    while True:
        try:
            if len(running) < MAX_IN_FLIGHT:
                batch = await asyncio.to_thread(
                    _dispatch_plan, active=tuple(running.values()), owner_turns=owner_turns,
                )
                for job in batch:
                    future = asyncio.create_task(_run_one(job))
                    running[future] = job
                    future.add_done_callback(running.pop)
            scheduler_heartbeat.beat()
            if running:
                # Refill a released text slot without waiting a full poll interval.
                await asyncio.wait(tuple(running), timeout=3, return_when=asyncio.FIRST_COMPLETED)
                continue
        except Exception as exc:
            scheduler_heartbeat.beat(error=True)
            logger.error("定时任务调度异常 | error=%s", redact_sensitive_text(exc))
        await asyncio.sleep(3)
