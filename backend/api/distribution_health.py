"""Read-only diagnostics. Process health and private task counts have separate scopes."""
import asyncio
import shutil
from collections import Counter
from datetime import datetime, timedelta
from time import monotonic

from fastapi import HTTPException
from sqlalchemy import String, and_, case, cast, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from auth.access import user_has_feature
from auth.tenant import current_tenant_is_admin, current_tenant_user_id
from bot.channel_utils import channel_identifier_key
from bot.local_api import RESERVE
from bot.scheduled_tasks import STALE_AFTER, UNCERTAIN
from bot.sender import DOWNLOAD_DIR
from bot.worker_health import PROCESS_STARTED, SEND_TIMEOUT, scheduler_heartbeat, send_heartbeat
from db.database import SessionLocal
from db.models import Account, CloneSendEvent, DouyinDelivery, ListenerSendEvent, ListenerTask, ScheduledTask


QUEUE_GRACE = 300


def _issue(issues, code, message):
    issues.append({"code": code, "message": message})


def _send_key(task_id, target, source_message_id, grouped_id):
    content = ("album", str(grouped_id)) if grouped_id else ("message", source_message_id)
    return task_id, channel_identifier_key(target), content


def _queue(state, owner, features, issues):
    sources = set()
    if "clone_tasks" in features:
        sources.add("clone")
    if "listener_tasks" in features:
        sources.update(("listener", "listener_catchup"))
    if not sources:
        return None, {}

    def visible(item):
        # Batch progress, video processing and per-clone cooldowns are not
        # messages waiting for the shared send lock.
        return (item.get("_owner_user_id") == owner and item.get("queue_kind") == "global_send"
                and item.get("source_type") in sources)

    now = monotonic()
    waiting = [item for item in state.waiting.values() if visible(item)]
    active = {CloneSendEvent: set(), ListenerSendEvent: set()}

    def track(item):
        model = CloneSendEvent if item["source_type"] == "clone" else ListenerSendEvent
        active[model].add(_send_key(item.get("task_id"), item.get("target_channel"),
                                    item.get("source_message_id"), item.get("grouped_id")))

    sending = 0
    if state.current and visible(state.current):
        if state.current["status"] == "sending":
            track(state.current)
            sending = 1
            if state.sending_since is not None and now - state.sending_since >= SEND_TIMEOUT:
                _issue(issues, "send_slow", "当前发送已持续至少 10 分钟，请核对大文件上传进度")
        else:
            waiting.append(state.current)
    for item in waiting:
        track(item)
    oldest = min((item["_queued_monotonic"] for item in waiting), default=None)
    if any(now - (item.get("_estimated_send_monotonic") or item["_queued_monotonic"]) >= QUEUE_GRACE
           for item in waiting):
        _issue(issues, "queue_delayed", "发送队列已超出预计等待时间至少 5 分钟")
    return {"waiting": len(waiting), "sending": sending,
            "oldest_wait_seconds": None if oldest is None else max(0, int(now - oldest))}, active


def _listeners(db, owner, live, issues):
    expected = Counter(
        tuple(row) for row in db.query(ListenerTask.id, ListenerTask.account_id, ListenerTask.source_channel)
        .join(Account, Account.id == ListenerTask.account_id)
        .filter(ListenerTask.owner_user_id == owner, ListenerTask.enabled.is_(True),
                Account.owner_user_id == owner, Account.enabled.is_(True))
    )
    missing = (expected - live).total()
    unexpected = (live - expected).total()
    if missing:
        _issue(issues, "listener_missing", "有已启用的监听未注册或账号离线，请检查监听任务")
    if unexpected:
        _issue(issues, "listener_unexpected", "发现多余或重复的监听注册，请检查监听任务")
    return {"expected": expected.total(), "registered": live.total(),
            "missing": missing, "unexpected": unexpected}


def _scheduled_receipts(db, owner, now, *, can_clone):
    # A scheduled occurrence has one live claim, then one result per target.
    # Inspect only the last attempt. Do not fetch post bodies or target lists.
    task = ScheduledTask
    active = task.status == "sending"
    expired = and_(task.claimed_at <= now - STALE_AFTER, task.updated_at <= now - STALE_AFTER)
    targets = func.json_each(task.clone_config, "$.last_target_results").table_valued("value")
    unknown_targets = (
        select(func.count()).select_from(targets)
        .where(func.json_extract(targets.c.value, "$.status") == "unknown").scalar_subquery()
    )
    unknown = case(
        (active, case((expired, 1), else_=0)),
        (task.last_error.startswith(UNCERTAIN), 1),
        (task.clone_config.is_not(None), unknown_targets),
        else_=0,
    )
    query = db.query(
        func.sum(case((active, 1), else_=unknown)), func.sum(unknown),
    ).filter(task.owner_user_id == owner, or_(active, task.last_status == "failed"))
    if not can_clone:
        # Match the scheduling list: plain posts may contain SQL NULL, JSON
        # null or an empty legacy settings object. Do not count clone failures.
        query = query.filter(func.coalesce(cast(task.clone_config, String), "null").in_(("null", "{}")))
    pending, uncertain = query.one()
    return pending or 0, uncertain or 0


def _receipts(db, owner, features, issues, now, active):
    if not features.intersection({"clone_tasks", "listener_tasks", "scheduled_tasks"}):
        return None
    pending = unknown = 0
    overdue = False
    if "scheduled_tasks" in features:
        pending, unknown = _scheduled_receipts(db, owner, now, can_clone="clone_tasks" in features)
    for model, required in (
        (CloneSendEvent, {"clone_tasks"}),
        (ListenerSendEvent, {"listener_tasks"}),
        (DouyinDelivery, {"ai_settings", "scheduled_tasks"}),
    ):
        if not required <= features:
            continue
        # A pre-restart in-flight send cannot still be waiting in this process.
        # Douyin has its own expiry and visibility window in douyin_publish.
        cutoff = PROCESS_STARTED
        conditions = [model.owner_user_id == owner, model.status.in_(("sending", "unknown"))]
        if model is DouyinDelivery:
            cutoff = now - timedelta(minutes=6)
            conditions.append(model.created_at >= now - timedelta(days=7))
        uncertain = or_(model.status == "unknown", model.created_at < cutoff)
        aged = and_(model.status == "sending", model.created_at >= cutoff,
                    model.created_at <= now - timedelta(seconds=SEND_TIMEOUT))
        count, unresolved, delayed = db.query(
            func.count(model.id), func.sum(case((uncertain, 1), else_=0)),
            func.count(case((aged, 1))),
        ).filter(*conditions).one()
        pending += count
        unknown += unresolved or 0
        if delayed and not overdue and model is not DouyinDelivery:
            # Only look up route keys when there is an aged intent AND a
            # possible match. Normal uploads or queued listener posts are live.
            current = active.get(model, set())
            if delayed > len(current):
                overdue = True
            else:
                rows = db.query(model.task_id, model.target, model.source_message_id, model.grouped_id).filter(
                    model.owner_user_id == owner, aged,
                ).limit(len(current) + 1)
                overdue = any(_send_key(*row) not in current for row in rows)
    if unknown:
        _issue(issues, "receipt_unknown", "有结果不明的投递回执，请先核对目标频道，避免重复发送")
    if overdue:
        _issue(issues, "receipt_overdue", "有回执至少 10 分钟未完成，当前未见对应投递活动，请核对目标频道")
    return {"pending": pending, "unknown": unknown}


def _disk(issues):
    try:
        usage = shutil.disk_usage(DOWNLOAD_DIR)
        percent = 100 * usage.free / usage.total
    except (OSError, ZeroDivisionError):
        _issue(issues, "disk_unavailable", "无法读取分发数据目录的磁盘余量")
        return {"free_bytes": None, "free_percent": None}
    if usage.free < RESERVE or percent < 5:
        _issue(issues, "disk_low", "分发数据目录可用空间不足 2 GiB 或 5%")
    return {"free_bytes": usage.free, "free_percent": round(percent, 2)}


def _worker(name, label, heartbeat, issues):
    snapshot = heartbeat.snapshot()
    problem = {"stale": "心跳超时", "stopped": "已停止或未启动", "error": "近期执行异常"}
    state = snapshot["state"]
    if state in problem:
        _issue(issues, f"{name}_{state}", label + problem[state])
    return snapshot


def _inspect(owner, features, tenant, live, system, issues, active):
    now = datetime.utcnow()
    starting = False
    if system is not None:
        system["disk"] = _disk(issues)
        starting = any(system[key]["state"] == "starting" for key in ("send_worker", "scheduler"))
    try:
        with SessionLocal() as db:
            if live is not None:
                tenant["listeners"] = _listeners(db, owner, live, issues)
            tenant["receipts"] = _receipts(db, owner, features, issues, now, active)
    except SQLAlchemyError:
        _issue(issues, "metrics_unavailable", "部分分发指标读取失败，请稍后重新检查")
    return {"status": "degraded" if issues else "starting" if starting else "ok",
            "checked_at": now.isoformat(timespec="seconds") + "Z",
            "tenant": tenant, "system": system, "issues": issues}


async def distribution_health(user, queue_state, live_routes):
    owner = current_tenant_user_id()
    if not owner or owner != user.get("id"):
        raise HTTPException(401, "缺少分发监控的用户身份")
    features = {key for key in ("clone_tasks", "listener_tasks", "scheduled_tasks", "ai_settings")
                if user_has_feature(user, key)}
    issues = []
    # Snapshot process-owned structures on their event loop. Offload only DB
    # and filesystem reads, retaining the authenticated context via to_thread.
    queue, active = _queue(queue_state, owner, features, issues)
    tenant = {"queue": queue, "listeners": None, "receipts": None}
    system = None
    if current_tenant_is_admin():
        system = {
            "send_worker": _worker("send_worker", "历史补发队列", send_heartbeat, issues),
            "scheduler": _worker("scheduler", "定时调度器", scheduler_heartbeat, issues),
        }
    live = None
    if "listener_tasks" in features:
        try:
            live = live_routes()
        except Exception:
            _issue(issues, "listeners_unavailable", "无法读取当前监听注册状态")
    return await asyncio.to_thread(_inspect, owner, features, tenant, live, system, issues, active)
