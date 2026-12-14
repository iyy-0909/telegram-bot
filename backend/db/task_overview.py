"""Task list metrics must not depend on the current event page or its filters."""
from datetime import timezone

from sqlalchemy import and_, func

from db.database import SessionLocal
from db.models import Account, CloneSendEvent, CloneTask, ListenerSendEvent, ListenerTask
from utils.time_utils import app_now
from utils.redaction import redact_sensitive_text


def event_overview(tasks, *, listener):
    model, event = (ListenerTask, ListenerSendEvent) if listener else (CloneTask, CloneSendEvent)
    stats = {task.id: dict(success=0, skipped=0, failed=0) for task in tasks}
    latest = {}
    if not stats:
        return stats, latest
    midnight = app_now().replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight.astimezone(timezone.utc).replace(tzinfo=None)
    # Ignore orphaned events and old rows with a reused task number.
    conditions = [
        event.task_id == model.id, event.owner_user_id == model.owner_user_id,
    ]
    if listener:
        conditions.extend([event.source_channel == model.source_channel, event.created_at >= model.created_at])
    with SessionLocal() as db:
        base = db.query(event).join(model, and_(*conditions)).filter(event.task_id.in_(list(stats)))
        counts = base.with_entities(event.task_id, event.event_type, func.count()).filter(
            event.created_at >= start,
        ).group_by(event.task_id, event.event_type)
        for task_id, kind, count in counts:
            if kind == "success":
                stats[task_id]["success"] += count
            elif kind in {"empty", "filtered", "disabled", "deduped", "skipped"}:
                stats[task_id]["skipped"] += count
            elif kind in {"failed", "error", "account_error", "bot_error", "permission_error"}:
                stats[task_id]["failed"] += count
        if listener:
            ranked = base.with_entities(
                event.id, func.row_number().over(
                    partition_by=event.task_id, order_by=(event.created_at.desc(), event.id.desc()),
                ).label("rank"),
            ).subquery()
            rows = db.query(event.task_id, event.event_type, event.message, event.error, event.time).join(
                ranked, ranked.c.id == event.id,
            ).filter(ranked.c.rank == 1)
            for task_id, kind, message, error, time in rows:
                latest[task_id] = {
                    "event_type": kind, "time": time,
                    "message": redact_sensitive_text(message or error or ""),
                }
    return stats, latest


def listener_states(tasks, groups, clients, *, accounts=None):
    registered = {
        (task_id, group["account_id"], group["source"])
        for group in groups for task_id in group["task_ids"]
    }
    if accounts is None:
        with SessionLocal() as db:
            accounts = dict(db.query(Account.id, Account.enabled).all())
    result = {}
    for task in tasks:
        client = clients.get(task.account_id)
        if not task.enabled:
            state = ("waiting_clone", "等待克隆") if task.status == "waiting_clone" else ("stopped", "已停止")
        elif task.account_id not in accounts:
            state = ("account_error", "账号不存在")
        elif not accounts[task.account_id]:
            state = ("account_error", "账号已停用")
        elif not client or not client.is_connected():
            state = ("account_error", "账号离线")
        elif (task.id, task.account_id, task.source_channel) not in registered:
            state = ("unregistered", "未注册")
        elif not task.last_received_at:
            state = ("waiting", "等待消息")
        else:
            state = ("running", "监听中")
        result[task.id] = {"runtime_status": state[0], "runtime_label": state[1]}
    return result
