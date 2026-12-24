"""Task list metrics must not depend on the current event page or its filters."""
from datetime import timedelta, timezone

from sqlalchemy import and_, case, func, select

from db.database import SessionLocal
from db.models import Account, CloneSendEvent, CloneTask, ListenerSendEvent, ListenerTask
from utils.time_utils import app_now
from utils.redaction import redact_sensitive_text


def _result(kind):
    if kind == "success":
        return "success"
    if kind in {"empty", "filtered", "disabled", "deduped", "skipped"}:
        return "skipped"
    if kind in {"failed", "error", "account_error", "bot_error", "permission_error"}:
        return "failed"
    return None


def _event_conditions(model, event):
    # Ignore orphaned events and old rows with a reused task number.
    conditions = [
        event.task_id == model.id, event.owner_user_id == model.owner_user_id,
    ]
    if model is ListenerTask:
        conditions.extend([event.source_channel == model.source_channel, event.created_at >= model.created_at])
    return conditions


def event_overview(tasks, *, listener):
    model, event = (ListenerTask, ListenerSendEvent) if listener else (CloneTask, CloneSendEvent)
    stats = {task.id: dict(success=0, skipped=0, failed=0) for task in tasks}
    latest = {}
    if not stats:
        return stats, latest
    midnight = app_now().replace(hour=0, minute=0, second=0, microsecond=0)
    start = midnight.astimezone(timezone.utc).replace(tzinfo=None)
    conditions = _event_conditions(model, event)
    with SessionLocal() as db:
        base = db.query(event).join(model, and_(*conditions)).filter(event.task_id.in_(list(stats)))
        counts = base.with_entities(event.task_id, event.event_type, func.count()).filter(
            event.created_at >= start,
        ).group_by(event.task_id, event.event_type)
        for task_id, kind, count in counts:
            result = _result(kind)
            if result:
                stats[task_id][result] += count
        if listener:
            # One ordered index seek per task, including days with no new events.
            # Correlate only the task so the inner query keeps its own event table.
            latest_id = (
                select(event.id).where(*conditions).correlate(model)
                .order_by(event.created_at.desc(), event.id.desc()).limit(1)
                .scalar_subquery()
            )
            rows = (
                db.query(event.task_id, event.event_type, event.message, event.error, event.time)
                .select_from(model).join(event, event.id == latest_id)
                .filter(model.id.in_(list(stats)))
            )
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


def _daily_results(db, model, event, midnight):
    # UTC boundaries match the task lists, including sub-second events at midnight.
    dates = [midnight - timedelta(days=n) for n in range(6, -1, -1)]
    days = [dict(date=d.date().isoformat(), success=0, skipped=0, failed=0) for d in dates]
    starts = [d.astimezone(timezone.utc).replace(tzinfo=None) for d in dates]
    bucket = case(*[(event.created_at < starts[i], i - 1) for i in range(1, 7)], else_=6)
    rows = (
        db.query(bucket, event.event_type, func.count()).select_from(event)
        .join(model, and_(*_event_conditions(model, event)))
        .filter(event.created_at >= starts[0], event.created_at < starts[-1] + timedelta(days=1))
        .group_by(bucket, event.event_type)
    )
    for index, kind, count in rows:
        result = _result(kind)
        if result:
            days[index][result] += count
    return days


def dashboard_summary(db, features, clients, registrations, workers):
    """Only aggregate visible resources. Never load queue entries or message content."""
    now = app_now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    data = {"status": "running", "checked_at": now.isoformat(timespec="seconds")}
    if "accounts" in features or "listener_tasks" in features:
        accounts = dict(db.query(Account.id, Account.enabled).all())
        if "accounts" in features:
            enabled = [key for key, active in accounts.items() if active]
            online = sum(1 for key in enabled if clients.get(key) and clients[key].is_connected())
            data["accounts"] = dict(online=online, enabled=len(enabled))
    if "listener_tasks" in features:
        tasks = db.query(ListenerTask.id, ListenerTask.account_id, ListenerTask.enabled,
                         ListenerTask.status, ListenerTask.source_channel, ListenerTask.last_received_at).all()
        states = listener_states(tasks, registrations, clients, accounts=accounts)
        active = sum(row["runtime_status"] in {"running", "waiting"} for row in states.values())
        data["listener"] = dict(
            total=len(tasks), running=active, abnormal=sum(bool(t.enabled) for t in tasks) - active,
            days=_daily_results(db, ListenerTask, ListenerSendEvent, midnight),
        )
    if "clone_tasks" in features:
        clones = db.query(CloneTask.id, CloneTask.enabled, CloneTask.status).all()
        data["clone"] = dict(
            total=len(clones), running=sum(t.id in workers for t in clones),
            abnormal=sum(
                1 for t in clones if t.enabled and (
                    t.status == "error" or (t.status == "running" and t.id not in workers)
                )
            ),
            days=_daily_results(db, CloneTask, CloneSendEvent, midnight),
        )
    return data
