import json
from datetime import datetime

from db.database import SessionLocal
from db.channel_overview import delete_task_links, reconcile_task_links
from db.models import ListenerTask, ListenerSentMessage
from bot.channel_utils import is_same_channel_identifier
from db.crud_bot import normalize_target_channel
from utils.redaction import redact_sensitive_text


DEFAULT_TASK_VALUES = {
    "owner_user_id": None,
    "name": "",
    "source_channel": "",
    "target_channels": "[]",
    "account_id": 1,
    "bot_id": None,
    "enabled": True,
    "status": "stopped",
    "blocked_keywords": "[]",
    "listen_required_keywords": "[]",
    "replace_words": "{}",
    "footer": "",
    "remove_contact_lines": True,
    "filter_qr_code": True,
    "ai_rewrite_enabled": False,
    "ai_rewrite_provider": "grok",
    "ai_rewrite_model": "",
    "ai_rewrite_prompt": "",
    "ai_prompt_template_id": None,
    "ai_prompt_mode": "fixed",
    "ai_rewrite_max_chars": 800,
    "ai_rewrite_ratio": 70,
    "ai_rewrite_failure_mode": "fallback",
    "use_random_head": False,
    "use_random_body": False,
    "use_random_footer": False,
    "footer_leading_blank_line": True,
    "selected_head_template_group_id": None,
    "selected_body_template_group_id": None,
    "selected_footer_template_group_id": None,
    "selected_filter_template_group_id": None,
    "selected_link_template_group_id": None,
    "selected_contact_template_group_id": None,
    "selected_head_template_id": None,
    "selected_body_template_id": None,
    "selected_footer_template_id": None,
    "album_wait_seconds": 3,
    "last_error": "",
    "clone_task_id": None,
}


def parse_target_channels(value):
    if not value:
        return []

    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]

    try:
        parsed = json.loads(value)
    except Exception:
        return []

    if not isinstance(parsed, list):
        return []

    return [str(item).strip() for item in parsed if str(item).strip()]


def find_listener_channel_conflict(source_channel, target_channels):
    for target in parse_target_channels(target_channels):
        if is_same_channel_identifier(source_channel, target):
            return target
    return ""


def validate_listener_channel_separation(source_channel, target_channels):
    conflict = find_listener_channel_conflict(source_channel, target_channels)
    if conflict:
        raise ValueError(f"监听任务的源频道不能同时作为目标频道：{conflict}")


def normalize_task_data(data):
    normalized = {}

    for key, default in DEFAULT_TASK_VALUES.items():
        value = data.get(key, default)

        if key in ("name", "source_channel", "footer", "last_error", "ai_rewrite_prompt", "ai_rewrite_failure_mode", "ai_rewrite_provider", "ai_rewrite_model"):
            value = str(value or "").strip()

        if key == "last_error":
            value = redact_sensitive_text(value)

        if key in ("target_channels", "blocked_keywords", "listen_required_keywords", "replace_words"):
            if isinstance(value, (list, dict)):
                value = json.dumps(value, ensure_ascii=False)
            value = value or default

        if key in ("account_id", "album_wait_seconds", "ai_rewrite_max_chars"):
            try:
                value = int(value or default)
            except (TypeError, ValueError):
                value = default
            value = max(value, 1)

        if key == "owner_user_id":
            if value in ("", 0):
                value = None
            elif value is not None:
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    value = None
                value = value if value and value > 0 else None

        if key == "ai_rewrite_max_chars":
            value = min(value, 4000)

        if key == "ai_rewrite_ratio":
            try:
                value = int(default if value is None else value)
            except (TypeError, ValueError):
                value = default
            value = max(0, min(value, 100))

        if key == "ai_rewrite_failure_mode" and value not in ("fallback", "skip"):
            value = "fallback"

        if key == "ai_prompt_mode" and value not in ("fixed", "auto"):
            value = "fixed"

        if key == "ai_rewrite_provider" and value not in ("grok", "deepseek"):
            value = "grok"

        if key == "bot_id":
            if value in ("", 0):
                value = None
            elif value is not None:
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    value = None
                value = value if value and value > 0 else None

        if key == "ai_prompt_template_id":
            if value in ("", 0):
                value = None
            elif value is not None:
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    value = None
                value = value if value and value > 0 else None

        if key == "clone_task_id" and value in ("", 0):
            value = None

        if (
            key.startswith("selected_")
            and (
                key.endswith("_template_id")
                or key.endswith("_template_group_id")
            )
        ):
            if value in ("", 0):
                value = None
            elif value is not None:
                try:
                    value = int(value)
                except (TypeError, ValueError):
                    value = None

        normalized[key] = value

    return normalized


def get_all_listener_tasks():
    db = SessionLocal()

    try:
        return db.query(ListenerTask).order_by(ListenerTask.id.desc()).all()
    finally:
        db.close()


def get_enabled_listener_tasks():
    db = SessionLocal()

    try:
        return (
            db.query(ListenerTask)
            .filter(ListenerTask.enabled == True)
            .all()
        )
    finally:
        db.close()


def get_listener_task(task_id: int):
    db = SessionLocal()

    try:
        return (
            db.query(ListenerTask)
            .filter(ListenerTask.id == task_id)
            .first()
        )
    finally:
        db.close()


def create_listener_task(data: dict):
    db = SessionLocal()

    try:
        normalized = normalize_task_data(data)
        validate_listener_channel_separation(
            normalized.get("source_channel"),
            normalized.get("target_channels"),
        )
        task = ListenerTask(**normalized)
        db.add(task)
        db.flush()
        reconcile_task_links(db, "listener", task)
        db.commit()
        db.refresh(task)
        return task
    finally:
        db.close()


def update_listener_task(task_id: int, data: dict):
    db = SessionLocal()

    try:
        task = (
            db.query(ListenerTask)
            .filter(ListenerTask.id == task_id)
            .first()
        )

        if not task:
            return None

        normalized = normalize_task_data({
            **{key: getattr(task, key) for key in DEFAULT_TASK_VALUES},
            **data,
        })
        validate_listener_channel_separation(
            normalized.get("source_channel"),
            normalized.get("target_channels"),
        )

        for key, value in normalized.items():
            setattr(task, key, value)

        task.updated_at = datetime.utcnow()
        reconcile_task_links(db, "listener", task)
        db.commit()
        db.refresh(task)
        return task
    finally:
        db.close()


def delete_listener_task(task_id: int):
    db = SessionLocal()

    try:
        task = (
            db.query(ListenerTask)
            .filter(ListenerTask.id == task_id)
            .first()
        )

        if not task:
            return False

        db.query(ListenerSentMessage).filter(
            ListenerSentMessage.listener_task_id == task_id
        ).delete()
        delete_task_links(db, "listener", task_id, task.owner_user_id)
        db.delete(task)
        db.commit()
        return True
    finally:
        db.close()


def delete_listener_tasks_by_clone_task_id(clone_task_id: int):
    db = SessionLocal()

    try:
        task_ids = [
            row.id
            for row in db.query(ListenerTask.id)
            .filter(ListenerTask.clone_task_id == clone_task_id)
            .all()
        ]

        if task_ids:
            for task_id in task_ids:
                task = db.query(ListenerTask).filter(ListenerTask.id == task_id).first()
                if task:
                    delete_task_links(db, "listener", task_id, task.owner_user_id)
            db.query(ListenerSentMessage).filter(
                ListenerSentMessage.listener_task_id.in_(task_ids)
            ).delete(synchronize_session=False)

        count = (
            db.query(ListenerTask)
            .filter(ListenerTask.clone_task_id == clone_task_id)
            .delete(synchronize_session=False)
        )

        db.commit()
        return count
    finally:
        db.close()


def sync_clone_task_to_listener_tasks(clone_task):
    db = SessionLocal()

    try:
        listener_requested = bool(getattr(clone_task, "enable_listener", False))
        clone_status = str(getattr(clone_task, "status", "") or "").strip().lower()
        linked_query = db.query(ListenerTask).filter(
            ListenerTask.clone_task_id == clone_task.id,
            ListenerTask.owner_user_id == getattr(clone_task, "owner_user_id", None),
        )

        if listener_requested and clone_status != "done":
            now = datetime.utcnow()
            suspended = (
                linked_query
                .filter(ListenerTask.enabled.is_(True))
                .update(
                    {
                        ListenerTask.enabled: False,
                        ListenerTask.status: "waiting_clone",
                        ListenerTask.updated_at: now,
                    },
                    synchronize_session=False,
                )
            )
            db.commit()
            return {
                "ok": True,
                "message": "listener waits for clone completion",
                "created": 0,
                "suspended": suspended,
            }

        linked = linked_query.order_by(ListenerTask.id.desc()).all()
        existing = None
        for row in linked:
            if existing is None and is_same_channel_identifier(row.source_channel, clone_task.source_channel):
                existing = row
                continue
            # A different source has its own message IDs. Retain the old history.
            row.enabled = False
            row.status = "stopped"
            row.clone_task_id = None

        if not listener_requested:
            if existing and (existing.enabled or existing.status == "waiting_clone"):
                existing.enabled = False
                existing.status = "clone_disabled"
            db.commit()
            return {
                "ok": True,
                "message": "listener disabled, history retained",
                "created": 0,
            }

        targets = parse_target_channels(clone_task.target_channels)
        skipped_targets = [
            target
            for target in targets
            if is_same_channel_identifier(clone_task.source_channel, target)
        ]
        targets = [target for target in targets if target not in skipped_targets]

        if not targets:
            if existing and (existing.enabled or existing.status == "waiting_clone"):
                existing.enabled = False
                existing.status = "clone_disabled"
            db.commit()
            return {
                "ok": False,
                "message": (
                    "同源同目标可以执行克隆，但不能创建监听任务"
                    if skipped_targets
                    else "target_channels empty"
                ),
                "created": 0,
                "skipped_same_channel_targets": skipped_targets,
            }

        values = dict(
            owner_user_id=getattr(clone_task, "owner_user_id", None),
            name=f"{clone_task.name} 实时监听",
            source_channel=clone_task.source_channel,
            target_channels=json.dumps(targets, ensure_ascii=False),
            account_id=clone_task.account_id,
            bot_id=getattr(clone_task, "bot_id", None),
            enabled=True,
            status="running",
            blocked_keywords=clone_task.blocked_keywords or "[]",
            listen_required_keywords="[]",
            replace_words=clone_task.replace_words or "{}",
            footer=clone_task.footer or "",
            remove_contact_lines=getattr(clone_task, "remove_contact_lines", True),
            filter_qr_code=getattr(clone_task, "filter_qr_code", True),
            ai_rewrite_enabled=getattr(clone_task, "ai_rewrite_enabled", False),
            ai_rewrite_provider=getattr(clone_task, "ai_rewrite_provider", "grok") or "grok",
            ai_rewrite_model=getattr(clone_task, "ai_rewrite_model", "") or "",
            ai_rewrite_prompt=getattr(clone_task, "ai_rewrite_prompt", "") or "",
            ai_prompt_template_id=getattr(clone_task, "ai_prompt_template_id", None),
            ai_prompt_mode=getattr(clone_task, "ai_prompt_mode", "fixed") or "fixed",
            ai_rewrite_max_chars=getattr(clone_task, "ai_rewrite_max_chars", 800) or 800,
            ai_rewrite_ratio=getattr(clone_task, "ai_rewrite_ratio", 70),
            ai_rewrite_failure_mode=getattr(clone_task, "ai_rewrite_failure_mode", "fallback") or "fallback",
            use_random_head=getattr(clone_task, "use_random_head", False),
            use_random_body=getattr(clone_task, "use_random_body", False),
            use_random_footer=getattr(clone_task, "use_random_footer", False),
            footer_leading_blank_line=(
                getattr(clone_task, "footer_leading_blank_line", True) is not False
            ),
            selected_head_template_group_id=getattr(clone_task, "selected_head_template_group_id", None),
            selected_body_template_group_id=getattr(clone_task, "selected_body_template_group_id", None),
            selected_footer_template_group_id=getattr(clone_task, "selected_footer_template_group_id", None),
            selected_filter_template_group_id=getattr(clone_task, "selected_filter_template_group_id", None),
            selected_link_template_group_id=getattr(clone_task, "selected_link_template_group_id", None),
            selected_contact_template_group_id=getattr(clone_task, "selected_contact_template_group_id", None),
            selected_head_template_id=getattr(clone_task, "selected_head_template_id", None),
            selected_body_template_id=getattr(clone_task, "selected_body_template_id", None),
            selected_footer_template_id=getattr(clone_task, "selected_footer_template_id", None),
            album_wait_seconds=3,
            last_error="",
            clone_task_id=clone_task.id,
        )
        if existing:
            # Keep listener-only settings, manual stops, timestamps and delivery receipts.
            for field, value in values.items():
                if field in {
                    "owner_user_id", "clone_task_id", "enabled", "status",
                    "listen_required_keywords", "album_wait_seconds", "last_error",
                }:
                    continue
                setattr(existing, field, value)
            if existing.status in {"waiting_clone", "clone_disabled"}:
                existing.enabled = True
                existing.status = "running"
            existing.updated_at = datetime.utcnow()
            task = existing
        else:
            task = ListenerTask(**values)
            db.add(task)
        db.flush()
        reconcile_task_links(db, "listener", task)
        db.commit()

        return {
            "ok": True,
            "message": (
                "listener task synced; same-channel targets skipped"
                if skipped_targets
                else "listener task synced"
            ),
            "created": 0 if existing else 1,
            "updated": 1 if existing else 0,
            "skipped_same_channel_targets": skipped_targets,
        }

    except Exception as e:
        db.rollback()
        return {
            "ok": False,
            "message": redact_sensitive_text(e),
            "created": 0,
        }

    finally:
        db.close()


def update_listener_status(task_id: int, enabled=None, status=None, last_error=None):
    db = SessionLocal()

    try:
        task = (
            db.query(ListenerTask)
            .filter(ListenerTask.id == task_id)
            .first()
        )

        if not task:
            return None

        if enabled is not None:
            task.enabled = bool(enabled)

        if status is not None:
            task.status = status

        if last_error is not None:
            task.last_error = redact_sensitive_text(last_error)

        task.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(task)
        return task
    finally:
        db.close()


def update_listener_last_received(task_ids):
    if not task_ids:
        return 0

    db = SessionLocal()

    try:
        now = datetime.utcnow()
        count = (
            db.query(ListenerTask)
            .filter(ListenerTask.id.in_(task_ids))
            .update(
                {
                    ListenerTask.last_received_at: now,
                    ListenerTask.updated_at: now,
                },
                synchronize_session=False,
            )
        )
        db.commit()
        return count
    finally:
        db.close()


def is_listener_message_sent(task_id: int, target_channel: str, source_message_id: int):
    db = SessionLocal()

    try:
        target = normalize_target_channel(target_channel)
        exists = (
            db.query(ListenerSentMessage)
            .filter(
                ListenerSentMessage.listener_task_id == task_id,
                ListenerSentMessage.target_channel == target,
                ListenerSentMessage.source_message_id == source_message_id,
                ListenerSentMessage.grouped_id.is_(None),
            )
            .first()
        )
        return exists is not None
    finally:
        db.close()


def is_listener_album_sent(task_id: int, target_channel: str, grouped_id):
    db = SessionLocal()

    try:
        target = normalize_target_channel(target_channel)
        exists = (
            db.query(ListenerSentMessage)
            .filter(
                ListenerSentMessage.listener_task_id == task_id,
                ListenerSentMessage.target_channel == target,
                ListenerSentMessage.grouped_id == str(grouped_id),
            )
            .first()
        )
        return exists is not None
    finally:
        db.close()


def mark_listener_message_sent(
    task_id: int,
    target_channel: str,
    source_message_id: int,
    grouped_id=None,
):
    db = SessionLocal()

    try:
        target = normalize_target_channel(target_channel)
        owner_user_id = db.query(ListenerTask.owner_user_id).filter(
            ListenerTask.id == task_id
        ).scalar()
        record = ListenerSentMessage(
            owner_user_id=owner_user_id,
            listener_task_id=task_id,
            target_channel=target,
            source_message_id=source_message_id,
            grouped_id=str(grouped_id) if grouped_id else None,
        )
        db.add(record)
        db.commit()
        db.refresh(record)
        return record
    except Exception:
        db.rollback()
        return None
    finally:
        db.close()
