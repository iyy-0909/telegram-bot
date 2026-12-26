from datetime import datetime

from sqlalchemy import func

from bot.channel_utils import channel_identifier_key
from bot.message_links import build_message_url, validate_message_range
from db.database import SessionLocal
from db.models import CloneSendEvent, CloneTask
from bot.logger import logger
from utils.redaction import redact_sensitive_text
from utils.time_utils import format_app_time


MAX_EVENTS = 50


class PendingDelivery(RuntimeError):
    """The request may have reached Telegram. An automatic repeat would be unsafe."""


def _pending_delivery(db, task_id, owner_user_id):
    row = db.query(CloneSendEvent.source_message_id, CloneSendEvent.target).filter(
        CloneSendEvent.task_id == task_id,
        CloneSendEvent.owner_user_id == owner_user_id,
        CloneSendEvent.status.in_(("sending", "unknown")),
    ).order_by(CloneSendEvent.id).first()
    if row:
        return f"源消息 {row.source_message_id} 到 {row.target} 的投递结果待核对，已阻止自动重发"
    return ""


def pending_delivery_message(task, *, db=None):
    """A 'sending' row left by a crash is just as ambiguous as a timeout."""
    if db is not None:
        return _pending_delivery(db, task.id, task.owner_user_id)
    with SessionLocal() as db:
        return _pending_delivery(db, task.id, task.owner_user_id)


def latest_delivered_source_id(task):
    """Bound recovery reads to already-charged groups when the limit is full."""
    with SessionLocal() as db:
        return db.query(func.max(CloneSendEvent.source_message_id)).filter(
            CloneSendEvent.task_id == task.id,
            CloneSendEvent.owner_user_id == task.owner_user_id,
            CloneSendEvent.status == "success",
        ).scalar() or 0


def _content_filter(task_id, owner_user_id, message_id, grouped_id, url):
    conditions = [
        CloneSendEvent.task_id == task_id,
        CloneSendEvent.owner_user_id == owner_user_id,
    ]
    if grouped_id:
        # The last ID of an album may change if the last member is removed.
        conditions.append(CloneSendEvent.grouped_id == str(grouped_id))
    else:
        conditions.extend([
            CloneSendEvent.source_message_id == message_id,
            CloneSendEvent.grouped_id.is_(None),
        ])
        if url:
            conditions.append(func.lower(CloneSendEvent.source_message_url) == url.lower())
    return conditions


def delivered_targets(task, source_message_id, grouped_id, *, include_filtered=False):
    """A partial batch has target receipts, but no whole-message marker yet."""
    with SessionLocal() as db:
        query = db.query(CloneSendEvent.target).filter(
            CloneSendEvent.task_id == task.id,
            CloneSendEvent.status.in_(("success", "filtered") if include_filtered else ("success",)),
        )
        if getattr(task, "owner_user_id", None):
            query = query.filter(CloneSendEvent.owner_user_id == task.owner_user_id)
        if grouped_id:
            query = query.filter(CloneSendEvent.grouped_id == str(grouped_id))
        else:
            url = build_message_url(task.source_channel, source_message_id)
            if url:
                query = query.filter(func.lower(CloneSendEvent.source_message_url) == url.lower())
            query = query.filter(
                CloneSendEvent.source_message_id == source_message_id,
                CloneSendEvent.grouped_id.is_(None),
            )
        return {channel_identifier_key(target) for target, in query}


def event_to_dict(event):
    return {
        "time": event.time or "",
        "review_version": event.created_at.isoformat() if (
            event.status in ("sending", "unknown") and event.created_at
        ) else None,
        "task_id": event.task_id,
        "target": event.target or "",
        "source_message_id": event.source_message_id,
        "target_chat_id": getattr(event, "target_chat_id", "") or "",
        "target_message_id": getattr(event, "target_message_id", None),
        "grouped_id": event.grouped_id,
        "source_message_url": event.source_message_url or "",
        "target_message_url": event.target_message_url or "",
        "event_type": getattr(event, "event_type", "") or "",
        "status": getattr(event, "status", "") or "",
        "message": getattr(event, "message", "") or "",
        "error": getattr(event, "error", "") or "",
        "message_type": getattr(event, "message_type", "") or "",
        "text": getattr(event, "text", "") or "",
        "caption": getattr(event, "caption", "") or "",
        "bot_id": getattr(event, "bot_id", None),
        "bot_name": getattr(event, "bot_name", "") or "",
    }


def prune_clone_send_events(db, limit: int = MAX_EVENTS):
    # 发送记录也是批量历史编辑的数据来源，不能再自动删除旧记录。
    return


def normalize_grouped_id(grouped_id):
    return str(grouped_id) if grouped_id else None


def find_existing_event(db, *, task_id, owner_user_id, target, source_message_id, grouped_id, source_message_url):
    query = db.query(CloneSendEvent).filter(
        *_content_filter(task_id, owner_user_id, source_message_id, grouped_id, source_message_url),
        func.lower(CloneSendEvent.target) == (target or "").lower(),
    )
    return query.order_by(CloneSendEvent.id.desc()).first()


def _charge_first_receipt(db, task_id, owner, message_id, grouped_id, url):
    # Count a group once in the same transaction as its first receipt.
    previous = db.query(CloneSendEvent.id).filter(
        *_content_filter(task_id, owner, message_id, grouped_id, url),
        CloneSendEvent.status == "success",
    ).first()
    if previous:
        return
    changed = db.query(CloneTask).filter_by(id=task_id, owner_user_id=owner).update(
        {CloneTask.clone_delivered_count: CloneTask.clone_delivered_count + 1},
        synchronize_session=False,
    )
    if changed != 1:
        raise RuntimeError("克隆任务已变更，无法保存投递进度")


def review_clone_receipt(owner, task_id, event_id, *, version, delivered, message_url, is_running):
    """Apply an operator's observation locally. Never start a worker or send a message."""
    from db.crud_users import lock_access_changes

    with SessionLocal.begin() as db:
        lock_access_changes(db)
        task = db.query(CloneTask).filter_by(id=task_id, owner_user_id=owner).with_for_update().first()
        row = db.query(CloneSendEvent).filter_by(
            id=event_id, task_id=task_id, owner_user_id=owner,
        ).with_for_update().first()
        if task is None or row is None:
            raise LookupError("任务或投递记录不存在")
        if task.status == "running" or is_running(task_id):
            raise PendingDelivery("任务仍在执行，请等待投递结束再核对")
        if (row.status not in ("sending", "unknown") or not row.created_at
                or row.created_at.isoformat() != version):
            raise PendingDelivery("该记录已更新，请重新查询核对结果")
        if delivered:
            try:
                mid, _ = validate_message_range(row.target, message_url, "", owner_user_id=owner, db=db)
            except ValueError:
                mid = None
            if not mid:
                raise ValueError("请粘贴该目标频道已收到的帖子链接，频道必须与投递记录一致")
            _charge_first_receipt(db, task_id, owner, row.source_message_id, row.grouped_id, row.source_message_url)
            row.target_message_id = mid
            row.target_message_url = build_message_url(row.target, mid)
            row.status = row.event_type = "success"
            row.message = "已人工核对目标帖子，恢复时跳过该目标"
        else:
            if message_url.strip():
                raise ValueError("已填写目标帖子链接，请先核对投递结果")
            row.status = row.event_type = "failed"
            row.message = "已人工核对未收到，手动恢复时可重试此目标"
        row.created_at = datetime.utcnow()
        row.time = format_app_time()
        db.flush()
        return {"ok": True, "id": event_id, "status": row.status}


def apply_event_fields(
    event,
    *,
    task_id,
    target,
    source_message_id,
    grouped_id,
    source_message_url,
    target_message_url,
    target_chat_id,
    target_message_id,
    message_type,
    text,
    caption,
    bot_id,
    bot_name,
    event_type,
    status,
    message,
    error,
):
    event.time = format_app_time()
    event.task_id = task_id
    event.target = target or ""
    event.source_message_id = source_message_id
    event.target_chat_id = target_chat_id or target or ""
    event.target_message_id = target_message_id
    event.grouped_id = normalize_grouped_id(grouped_id)
    event.source_message_url = source_message_url or ""
    event.target_message_url = target_message_url or ""
    event.event_type = event_type or status or ""
    event.status = status or event_type or ""
    event.message = message or ""
    event.error = error or ""
    event.message_type = message_type or ""
    event.text = text or ""
    event.caption = caption or ""
    event.bot_id = bot_id
    event.bot_name = bot_name or ""


def add_clone_send_event(
    *,
    task_id,
    target,
    source_message_id,
    grouped_id,
    source_message_url,
    target_message_url,
    album_source_ids="",
    target_chat_id="",
    target_message_id=None,
    message_type="",
    text="",
    caption="",
    bot_id=None,
    bot_name="",
    event_type="success",
    status="success",
    message="",
    error="",
    durable=False,
    expected_owner=None,
):
    db = SessionLocal()

    try:
        # Serialize the read and write of a dispatch claim, including workers
        # briefly overlapping during a restart. Never hold the lock over I/O.
        if durable and db.bind.dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        task = db.query(CloneTask.owner_user_id, CloneTask.status, CloneTask.enabled).filter(
            CloneTask.id == task_id,
        ).first()
        owner_user_id = task.owner_user_id if task else None
        if expected_owner is not None and owner_user_id != expected_owner:
            raise PermissionError("克隆任务归属发生变化，无法写入回执")
        if status == "sending":
            # A pause can win the write lock after queue validation. Only the
            # intent is cancellable here. Never discard a late success receipt.
            if not task or not task.enabled or task.status in ("paused", "stopped", "error"):
                return {"status": "cancelled"}
            pending = _pending_delivery(db, task_id, owner_user_id)
            if pending:
                raise PendingDelivery(pending)
        event = find_existing_event(
            db,
            task_id=task_id,
            owner_user_id=owner_user_id,
            source_message_url=source_message_url,
            target=target,
            source_message_id=source_message_id,
            grouped_id=grouped_id,
        )

        if event is None:
            event = CloneSendEvent(
                task_id=task_id,
                owner_user_id=owner_user_id,
            )
            db.add(event)
        elif event.owner_user_id is None:
            event.owner_user_id = owner_user_id

        if event.status == "success":
            return event_to_dict(event)
        if event.status in ("sending", "unknown"):
            if not durable or event.status == "unknown":
                return event_to_dict(event)
        if durable and status == "success":
            _charge_first_receipt(db, task_id, owner_user_id, source_message_id, grouped_id, source_message_url)
        if album_source_ids:
            event.album_source_ids = album_source_ids
        event.created_at = datetime.utcnow()
        apply_event_fields(
            event,
            task_id=task_id,
            target=target,
            source_message_id=source_message_id,
            grouped_id=grouped_id,
            source_message_url=source_message_url,
            target_message_url=target_message_url,
            target_chat_id=target_chat_id,
            target_message_id=target_message_id,
            message_type=message_type,
            text=text,
            caption=caption,
            bot_id=bot_id,
            bot_name=bot_name,
            event_type=event_type,
            status=status,
            message=message,
            error=error,
        )
        db.flush()
        prune_clone_send_events(db)
        result = event_to_dict(event)
        db.commit()
        return result

    except Exception as e:
        db.rollback()
        if durable:
            raise
        logger.warning("写入克隆发送记录失败 | %s", redact_sensitive_text(e))
        return {
            "time": format_app_time(),
            "task_id": task_id,
            "target": target or "",
            "source_message_id": source_message_id,
            "target_chat_id": target_chat_id or target or "",
            "target_message_id": target_message_id,
            "grouped_id": grouped_id,
            "source_message_url": source_message_url or "",
            "target_message_url": target_message_url or "",
            "event_type": event_type or status or "",
            "status": status or event_type or "",
            "message": message or "",
            "error": error or "",
            "message_type": message_type or "",
            "text": text or "",
            "caption": caption or "",
            "bot_id": bot_id,
            "bot_name": bot_name or "",
        }

    finally:
        db.close()


def get_clone_send_events(limit: int = MAX_EVENTS, task_id=None):
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = MAX_EVENTS

    if limit < 1:
        limit = MAX_EVENTS

    limit = min(limit, 1000 if task_id is not None else MAX_EVENTS)
    db = SessionLocal()

    try:
        query = db.query(CloneSendEvent)
        if task_id is not None:
            query = query.filter(CloneSendEvent.task_id == int(task_id))
        rows = query.order_by(CloneSendEvent.created_at.desc(), CloneSendEvent.id.desc()).limit(limit * 3).all()
        events = []
        seen = set()

        for event in rows:
            key = (
                event.task_id,
                event.target or "",
                normalize_grouped_id(event.grouped_id) or event.source_message_id,
            )
            if key in seen:
                continue

            seen.add(key)
            events.append(event_to_dict(event))

            if len(events) >= limit:
                break

        return events

    finally:
        db.close()
