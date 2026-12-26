from db.ai_profiles import bind_task_provider
from db.database import SessionLocal
from db.models import Account, CloneTask, CloneSendEvent, SentMessage
from db.channel_overview import delete_task_links, reconcile_task_links
from db.crud_users import lock_access_changes
from bot.channel_utils import is_same_channel_identifier
from bot.message_links import validate_message_range


NUMERIC_DEFAULTS = {
    "single_delay": 3,
    "album_delay": 8,
    "target_delay": 2,
}

OPTIONAL_NUMERIC_FIELDS = {
    "account_id",
    "bot_id",
    "selected_head_template_group_id",
    "selected_body_template_group_id",
    "selected_footer_template_group_id",
    "selected_filter_template_group_id",
    "selected_link_template_group_id",
    "selected_contact_template_group_id",
    "selected_head_template_id",
    "selected_body_template_id",
    "selected_footer_template_id",
    "ai_prompt_template_id",
}


def resolve_clone_account_id(db, account_id=None):
    if account_id not in (None, "", 0):
        try:
            requested_id = int(account_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("采集账号格式不正确") from exc

        account = db.query(Account).filter(
            Account.id == requested_id,
            Account.enabled == True,
        ).first()
        if not account:
            raise ValueError("所选采集账号不存在或未启用")
        return account.id

    account = db.query(Account).filter(
        Account.is_default == True,
        Account.enabled == True,
    ).order_by(Account.id.asc()).first()
    if not account:
        raise ValueError("未选择采集账号，且账号管理中没有启用的全局默认账号")
    return account.id


def normalize_numeric_fields(data: dict):
    normalized = dict(data or {})

    for key, default in NUMERIC_DEFAULTS.items():
        if key not in normalized:
            continue

        try:
            value = int(normalized.get(key))
        except (TypeError, ValueError):
            value = default

        if value < 1:
            value = default

        normalized[key] = value

    for key in OPTIONAL_NUMERIC_FIELDS:
        if key not in normalized:
            continue

        value = normalized.get(key)

        if value in ("", 0):
            normalized[key] = None
            continue

        if value is not None:
            try:
                value = int(value)
            except (TypeError, ValueError):
                value = None

        normalized[key] = value if value and value > 0 else None

    if "ai_prompt_mode" in normalized and normalized["ai_prompt_mode"] not in ("fixed", "auto", "routed"):
        normalized["ai_prompt_mode"] = "auto"

    if "ai_rewrite_ratio" in normalized:
        try:
            ratio = int(normalized.get("ai_rewrite_ratio"))
        except (TypeError, ValueError):
            ratio = 70
        normalized["ai_rewrite_ratio"] = max(0, min(ratio, 100))

    return normalized


def effective_clone_limit(task):
    """Legacy desktop tasks silently stored 100 even when the user set no limit."""
    value = int(getattr(task, "clone_limit", 0) or 0)
    if value == 100 and not getattr(task, "clone_limit_explicit", False):
        return 0
    return max(0, value)


def _validate_clone_fields(db, data, task=None):
    if "enabled" in data and not isinstance(data["enabled"], bool):
        raise ValueError("请选择是否启用任务")
    if data.get("status") == "running" and not data.get("enabled", getattr(task, "enabled", True)):
        raise ValueError("任务已停用，请先启用后再启动")
    if task and task.status == "running" and data.get("enabled") is False:
        data.setdefault("status", "stopped")
    if "clone_limit" in data:
        value = data["clone_limit"]
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 2147483647:
            raise ValueError("克隆数量上限应为非负整数，0 表示不限")
        data["clone_limit_explicit"] = True
    if not {"source_channel", "start_message_url", "end_message_url"}.intersection(data):
        return
    source = data.get("source_channel", getattr(task, "source_channel", None))
    if not str(source or "").strip():
        raise ValueError("请输入源频道")
    if task and not is_same_channel_identifier(task.source_channel, source):
        if (task.status in {"running", "paused"} or task.last_message_id or task.clone_delivered_count
                or db.query(SentMessage.id).filter_by(task_id=task.id).first()
                or db.query(CloneSendEvent.id).filter_by(task_id=task.id).first()):
            raise ValueError("该克隆任务正在运行或已有投递历史，切换源频道请新建任务")
    validate_message_range(
        source, data.get("start_message_url", getattr(task, "start_message_url", "")),
        data.get("end_message_url", getattr(task, "end_message_url", "")),
        owner_user_id=getattr(task, "owner_user_id", None) or data.get("owner_user_id"), db=db,
    )


def get_all_clone_tasks():
    """获取所有克隆任务"""
    db = SessionLocal()

    try:
        return db.query(CloneTask).all()
    finally:
        db.close()


def get_clone_task(task_id: int):
    """根据 ID 获取单个克隆任务"""
    db = SessionLocal()

    try:
        return db.query(CloneTask).filter(
            CloneTask.id == task_id
        ).first()
    finally:
        db.close()


def create_clone_task(data: dict):
    """创建克隆任务"""
    db = SessionLocal()

    try:
        data = normalize_numeric_fields(data)
        bind_task_provider(db, data.get("owner_user_id"), data, creating=True)
        # Non-HTTP creation paths use the same explicit default as both editors.
        data.setdefault("clone_limit", 100)
        _validate_clone_fields(db, data)
        data["account_id"] = resolve_clone_account_id(
            db,
            data.get("account_id"),
        )
        task = CloneTask(**data)

        db.add(task)
        db.flush()
        reconcile_task_links(db, "clone", task)
        db.commit()
        db.refresh(task)

        return task
    finally:
        db.close()


def update_clone_task(task_id: int, data: dict):
    """更新克隆任务"""
    db = SessionLocal()

    try:
        if {"source_channel", "ai_rewrite_provider", "enabled"}.intersection(data) or data.get("status") == "running":
            lock_access_changes(db)
        task = db.query(CloneTask).filter(
            CloneTask.id == task_id
        ).with_for_update().first()

        if not task:
            return None

        data = normalize_numeric_fields(data)
        bind_task_provider(db, task.owner_user_id, data, locked=True, previous=task.ai_rewrite_provider)
        _validate_clone_fields(db, data, task)
        if "account_id" in data:
            data["account_id"] = resolve_clone_account_id(
                db,
                data.get("account_id"),
            )

        for key, value in data.items():
            if hasattr(task, key):
                setattr(task, key, value)

        reconcile_task_links(db, "clone", task)
        db.commit()
        db.refresh(task)

        return task
    finally:
        db.close()


def update_clone_progress(task_id: int, message_id: int):
    """更新克隆进度"""
    db = SessionLocal()

    try:
        task = db.query(CloneTask).filter(
            CloneTask.id == task_id
        ).first()

        if task:
            task.last_message_id = message_id
            db.commit()

        return task
    finally:
        db.close()


def delete_clone_task(task_id: int):
    """序列化投递登记与删除。待核对时必须保留任务及关联配置。"""
    from bot.clone_send_events import PendingDelivery, pending_delivery_message
    from db.crud import delete_channel_rules_by_clone_task_id
    from db.crud_listener import delete_listener_tasks_by_clone_task_id

    with SessionLocal.begin() as db:
        lock_access_changes(db)
        task = db.query(CloneTask).filter_by(id=task_id).with_for_update().first()
        if not task:
            return None
        owner = task.owner_user_id
        if pending_delivery_message(task, db=db):
            raise PendingDelivery("仍有在途或待核对的投递，请先到执行记录核对回执，再删除任务")
        listeners = delete_listener_tasks_by_clone_task_id(db, task_id, owner)
        rules = delete_channel_rules_by_clone_task_id(db, task_id, owner)
        delete_task_links(db, "clone", task_id, owner)
        db.delete(task)
        return {"deleted_listener_tasks": listeners, "deleted_listener_rules": rules}
