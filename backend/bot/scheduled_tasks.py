"""Send alarms once per occurrence. A lost receipt is never a reason to resend."""
import asyncio
from datetime import datetime, timedelta

from sqlalchemy import and_, or_

from auth.runtime_access import get_owner_runtime_access
from auth.tenant import tenant_scope
from bot.bot_sender import BotApiNetworkError, bot_send_single_file, bot_send_text
from bot.scheduled_video import video_path
from bot.logger import logger
from db.crud_scheduled_tasks import BEIJING, repeat_period, resolve_target, validate_clone, window_length
from db.crud_users import lock_access_changes
from db.database import SessionLocal
from db.models import ScheduledTask
from utils.redaction import redact_sensitive_text


STALE_AFTER = timedelta(minutes=10)
UNCERTAIN = "未收到确认，可能已发送。请核对频道，系统不会重复发送本次消息。"
MAX_IN_FLIGHT = 8


def due_tasks(now=None, limit=MAX_IN_FLIGHT):
    # Only collect IDs here. Load all content and credentials under the owner's scope.
    now = now or datetime.utcnow()
    with SessionLocal() as db:
        return db.query(ScheduledTask.owner_user_id, ScheduledTask.id).filter(or_(
            and_(ScheduledTask.status == "pending", ScheduledTask.next_run_at <= now),
            and_(ScheduledTask.status == "sending", ScheduledTask.claimed_at <= now - STALE_AFTER,
                 ScheduledTask.updated_at <= now - STALE_AFTER),
        )).order_by(ScheduledTask.next_run_at, ScheduledTask.id).limit(limit).all()


def _record(db, task, now, status, error="", message_id=None, *, pause=False, media_result=""):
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
    if task.clone_config and (media_result or "last_media_result" in task.clone_config):
        config = dict(task.clone_config)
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


def _claim(owner, task_id, now):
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
        slot = task.next_run_at
        period = repeat_period(task.repeat, task.interval_minutes)
        if period:
            slot += ((now - slot) // period) * period
        if now - slot >= window_length(task):
            _record(db, task, now, "missed", "已超过本次发送时段，未补发")
            return None

        access = get_owner_runtime_access(owner, "scheduled_tasks", now=now, db=db)
        if not access.allowed:
            _record(db, task, now, "failed", access.message, pause=True)
            return None
        try:
            _, bot, target = resolve_target(db, owner, task.my_channel_id, task.target_channel)
            if task.clone_config:
                if task.video is not None:
                    raise ValueError("单条克隆不能附带定时视频，请重新编辑")
                validate_clone(db, task, now)
        except ValueError as exc:
            _record(db, task, now, "failed", str(exc), pause=True)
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


def _finish(owner, task_id, claimed_at, now, message_id, error, filtered=False, media_result=""):
    with SessionLocal.begin() as db:
        task = db.query(ScheduledTask).filter_by(
            id=task_id, owner_user_id=owner, status="sending", claimed_at=claimed_at,
        ).first()
        if task:
            status = "failed" if error else "filtered" if filtered else "sent"
            _record(db, task, now or datetime.utcnow(), status, error, message_id,
                    media_result=media_result)


async def dispatch_task(owner, task_id, *, now=None):
    with tenant_scope(owner):
        delivery = await asyncio.to_thread(_claim, owner, task_id, now)
        if not delivery:
            return
        claimed_at, token, target, content, content_is_html, markup, channel_id, clone, video = delivery
        if clone:
            from bot.scheduled_clone import CloneError, deliver

            filtered, message_id, error, media_result = False, None, "", ""
            heartbeat = asyncio.create_task(_heartbeat(owner, task_id, claimed_at))
            try:
                async with asyncio.timeout(STALE_AFTER.total_seconds() - 5) as watchdog:
                    message_id, error, filtered, media_result = await deliver(
                        owner, task_id, claimed_at, channel_id, clone, markup, watchdog=watchdog,
                    )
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
                                    filtered, media_result)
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


async def _run_one(owner, task_id):
    try:
        await dispatch_task(owner, task_id)
    except Exception as exc:
        logger.error("定时任务处理异常 | task_id=%s | error=%s", task_id, redact_sensitive_text(exc))


async def scheduled_task_worker():
    running = set()
    while True:
        try:
            capacity = MAX_IN_FLIGHT - len(running)
            if capacity:
                for owner, task_id in await asyncio.to_thread(due_tasks, limit=capacity):
                    job = asyncio.create_task(_run_one(owner, task_id))
                    running.add(job)
                    job.add_done_callback(running.discard)
        except Exception as exc:
            logger.error("定时任务调度异常 | error=%s", redact_sensitive_text(exc))
        await asyncio.sleep(3)
