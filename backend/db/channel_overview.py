"""Channel-centred task, delivery-bot and search-bot read models."""

from collections import defaultdict

from sqlalchemy import and_, func, inspect

from bot.channel_utils import channel_identifier_key, normalize_channel_list
from db.database import SessionLocal
from db.task_overview import listener_states
from db.models import (
    Account,
    AccountManagedChannel,
    BotAccount,
    CloneTask,
    ListenerSentMessage,
    ListenerTask,
    MyChannel,
    ScheduledTask,
    SearchBot,
    SearchBotChannelSubmission,
    SentMessage,
    TargetBotBinding,
    TaskChannelLink,
)
from utils.redaction import redact_sensitive_text


TASK_MODELS = {"listener": ListenerTask, "clone": CloneTask}


def disabled_target_keys(task_type, task, session_factory=SessionLocal):
    """Match both current identifiers and the stable link for a renamed channel."""
    owner = getattr(task, "owner_user_id", None)
    if not owner:
        return set()
    with session_factory() as db:
        disabled = db.query(MyChannel.id, MyChannel.username, MyChannel.chat_id).filter(
            MyChannel.owner_user_id == owner,
            MyChannel.status == "disabled",
        ).all()
        if not disabled:
            return set()
        keys = set(_channel_index(disabled))
        links = db.query(TaskChannelLink.channel_value).filter(
            TaskChannelLink.owner_user_id == owner,
            TaskChannelLink.my_channel_id.in_([row.id for row in disabled]),
            TaskChannelLink.task_type == task_type,
            TaskChannelLink.task_id == task.id,
            TaskChannelLink.role == "target",
        )
        keys.update(channel_identifier_key(value) for value, in links)
        return keys


def _channel_index(channels):
    index = defaultdict(set)
    for channel in channels:
        for value in (channel.username, channel.chat_id):
            key = channel_identifier_key(value)
            if key:
                index[key].add(channel.id)
    return index


def _task_values(task):
    values = [("target", value) for value in normalize_channel_list(task.target_channels)]
    source = str(task.source_channel or "").strip()
    if source:
        values.append(("source", source))
    return values


def reconcile_task_links(db, task_type, task):
    """Keep stable links when the channel username changes but task text does not."""
    if task_type not in TASK_MODELS:
        raise ValueError("unsupported task type")
    if not task.id or not task.owner_user_id:
        return
    if not inspect(db.connection()).has_table(TaskChannelLink.__tablename__):
        return

    channels = db.query(MyChannel).filter(MyChannel.owner_user_id == task.owner_user_id).all()
    channel_ids = _channel_index(channels)
    existing = db.query(TaskChannelLink).filter(
        TaskChannelLink.owner_user_id == task.owner_user_id,
        TaskChannelLink.task_type == task_type,
        TaskChannelLink.task_id == task.id,
    ).all()
    _sync_links(db, task_type, task, channel_ids, existing)


def _sync_links(db, task_type, task, channel_ids, existing):
    previous = defaultdict(set)
    for link in existing:
        previous[(link.role, channel_identifier_key(link.channel_value))].add(link.my_channel_id)

    desired = {}
    for role, value in _task_values(task):
        key = channel_identifier_key(value)
        matches = previous.get((role, key)) or channel_ids.get(key, set())
        if len(matches) == 1:
            desired[(role, next(iter(matches)))] = value

    retained = set()
    for link in existing:
        identity = (link.role, link.my_channel_id)
        if identity in desired:
            if link.channel_value != desired[identity]:
                link.channel_value = desired[identity]
            retained.add(identity)
        else:
            db.delete(link)
    for identity, value in desired.items():
        if identity not in retained:
            db.add(TaskChannelLink(
                owner_user_id=task.owner_user_id,
                task_type=task_type,
                task_id=task.id,
                my_channel_id=identity[1],
                role=identity[0],
                channel_value=value,
            ))


def backfill_task_links(db):
    owners = {owner for model in TASK_MODELS.values()
              for owner, in db.query(model.owner_user_id).distinct() if owner}
    for owner in owners:
        reconcile_owner_tasks(db, owner)
    db.commit()


def reconcile_owner_tasks(db, owner_user_id):
    if not owner_user_id:
        return
    inspector = inspect(db.connection())
    if not inspector.has_table(TaskChannelLink.__tablename__):
        return
    # Keep pending renames visible even with SessionLocal(autoflush=False).
    channels = db.query(MyChannel).filter_by(owner_user_id=owner_user_id).all()
    channel_ids = _channel_index(channels)
    existing = defaultdict(list)
    for link in db.query(TaskChannelLink).filter_by(owner_user_id=owner_user_id):
        existing[link.task_type, link.task_id].append(link)
    for task_type, model in TASK_MODELS.items():
        if not inspector.has_table(model.__tablename__):
            continue
        tasks = db.query(model.id, model.owner_user_id, model.source_channel, model.target_channels).filter(
            model.owner_user_id == owner_user_id)
        for task in tasks:
            _sync_links(db, task_type, task, channel_ids, existing[task_type, task.id])


def delete_task_links(db, task_type, task_id, owner_user_id):
    if inspect(db.connection()).has_table(TaskChannelLink.__tablename__):
        db.query(TaskChannelLink).filter(
            TaskChannelLink.owner_user_id == owner_user_id,
            TaskChannelLink.task_type == task_type,
            TaskChannelLink.task_id == task_id,
        ).delete(synchronize_session=False)


def channel_task_references(db, channel):
    """Include historical aliases and tasks created before link backfill."""
    inspector = inspect(db.connection())
    owner = channel.owner_user_id
    links = defaultdict(set)
    if inspector.has_table(TaskChannelLink.__tablename__):
        for link in db.query(TaskChannelLink).filter_by(owner_user_id=owner, my_channel_id=channel.id):
            links[(link.task_type, link.task_id)].add(channel_identifier_key(link.channel_value))
    keys = set(_channel_index([channel]))
    references = []
    if inspector.has_table(ScheduledTask.__tablename__):
        scheduled = db.query(ScheduledTask.id, ScheduledTask.my_channel_id, ScheduledTask.clone_config)
        for task in scheduled.filter_by(owner_user_id=owner):
            settings = (task.clone_config or {}).get("settings", {})
            if task.my_channel_id == channel.id or channel.id in settings.get("additional_channel_ids", []):
                references.append(f"定时 #{task.id}")
    for kind, model in TASK_MODELS.items():
        if not inspector.has_table(model.__tablename__):
            continue
        for task in db.query(model).filter_by(owner_user_id=owner):
            aliases = keys | links[(kind, task.id)]
            if any(channel_identifier_key(value) in aliases for _, value in _task_values(task)):
                references.append(("监听" if kind == "listener" else "克隆") + f" #{task.id}")
    return references


def delete_channel_links(db, channel):
    if inspect(db.connection()).has_table(TaskChannelLink.__tablename__):
        db.query(TaskChannelLink).filter(
            TaskChannelLink.owner_user_id == channel.owner_user_id,
            TaskChannelLink.my_channel_id == channel.id,
        ).delete(synchronize_session=False)


def latest_submissions_by_channel(db, channel_ids):
    if not channel_ids:
        return {}
    sub = SearchBotChannelSubmission
    # Select the newest attempt before checking its result: a later block supersedes a success.
    latest_ids = db.query(func.max(sub.id)).filter(
        sub.my_channel_id.in_(channel_ids),
    ).group_by(sub.owner_user_id, sub.my_channel_id, sub.search_bot_id).scalar_subquery()
    rows = db.query(sub, SearchBot, Account.id, Account.username).join(
        MyChannel, and_(MyChannel.id == sub.my_channel_id, MyChannel.owner_user_id == sub.owner_user_id),
    ).outerjoin(
        SearchBot, and_(SearchBot.id == sub.search_bot_id, SearchBot.owner_user_id == sub.owner_user_id),
    ).outerjoin(
        Account, and_(Account.id == sub.account_id, Account.owner_user_id == sub.owner_user_id),
    ).filter(sub.id.in_(latest_ids)).order_by(sub.id.desc()).all()

    account_ids = {account_id for _, _, account_id, _ in rows if account_id}
    identities = {}
    if account_ids:
        managed = AccountManagedChannel
        # A system account number is not a Telegram ID. Only use a consistent synced identity.
        identities = {
            (owner, account): telegram_id
            for owner, account, telegram_id in db.query(
                managed.owner_user_id, managed.account_id, func.max(managed.telegram_user_id),
            ).filter(
                managed.active.is_(True), managed.account_id.in_(account_ids), managed.telegram_user_id != "",
            ).group_by(managed.owner_user_id, managed.account_id).having(
                func.count(func.distinct(managed.telegram_user_id)) == 1,
            )
        }
    result = defaultdict(list)
    for row, bot, _, username in rows:
        result[row.my_channel_id].append({
            "search_bot_id": row.search_bot_id,
            "name": (bot and (bot.name or bot.username)) or f"机器人 #{row.search_bot_id}",
            "username": (bot and bot.username) or "",
            "bot_status": (bot and bot.status) or "unknown",
            "account_id": row.account_id,
            "account_username": username or "",
            "telegram_user_id": (
                identities.get((row.owner_user_id, row.account_id), "")
                if row.account_id else row.manual_account_id or ""
            ),
            "submit_status": row.submit_status or "unknown",
            "review_status": row.review_status or "unknown",
            "collection_status": row.collection_status or "unknown",
            "block_status": row.block_status or "unknown",
            "is_current": row.collection_status == "collected" and row.block_status != "blocked",
            "last_error": redact_sensitive_text(row.last_error),
            "last_checked_at": str(row.last_checked_at or ""),
            "submitted_at": str(row.submitted_at or ""),
        })
    return result


def is_collected(item):
    return item["collection_status"] == "collected" and item["block_status"] != "blocked"


def collection_label(collections):
    if any(is_collected(item) for item in collections):
        return "已收录"
    if any(item["review_status"] == "reviewing" for item in collections):
        return "审核中"
    return "未收录"


def _task_counts(db, model, column, owner_user_id, ids):
    if not ids:
        return {}
    return {
        int(task_id): int(count)
        for task_id, count in db.query(column, func.count(model.id)).filter(
            model.owner_user_id == owner_user_id,
            column.in_(ids),
        ).group_by(column).all()
    }


def _legacy_runtime_rows(db, kind, channel_ids):
    link = TaskChannelLink
    model = TASK_MODELS[kind]
    query = db.query(
        link.my_channel_id, link.role, MyChannel.status.label("channel_status"),
        model.id, model.enabled, model.status,
    ).select_from(link).join(MyChannel, and_(
        MyChannel.id == link.my_channel_id, MyChannel.owner_user_id == link.owner_user_id,
    )).join(model, and_(
        model.id == link.task_id, model.owner_user_id == link.owner_user_id,
    )).filter(link.task_type == kind, link.my_channel_id.in_(channel_ids))
    if kind == "listener":
        query = query.add_columns(
            model.account_id, model.source_channel, model.last_received_at,
            Account.enabled.label("account_enabled"),
        ).outerjoin(Account, and_(
            Account.id == model.account_id, Account.owner_user_id == model.owner_user_id,
        ))
    return query.all()


def channel_task_activity(channel_ids, *, include_listener, include_clone, registrations,
                          client_for_account, workers, use_runtime_view=False):
    """Use the same live state for list counts and the channel detail filter."""
    activity = defaultdict(dict)
    if not channel_ids:
        return activity
    with SessionLocal() as db:
        kinds = [k for k, allowed in (("listener", include_listener), ("clone", include_clone)) if allowed]
        if not kinds:
            return activity
        grouped = defaultdict(list)
        if use_runtime_view:
            from db.channel_reads import runtime_rows
            for row in runtime_rows(db, channel_ids, kinds):
                grouped[row.kind].append(row)
        for kind in kinds:
            rows = grouped[kind] if use_runtime_view else _legacy_runtime_rows(db, kind, channel_ids)
            if kind == "listener":
                listeners = {row.id: row for row in rows}
                accounts = {row.account_id: row.account_enabled for row in rows if row.account_enabled is not None}
                states = listener_states(
                    listeners.values(), registrations, {key: client_for_account(key) for key in accounts},
                    accounts=accounts,
                )
            for row in rows:
                key = (kind, row.id)
                tasks = activity[row.my_channel_id]
                # A disabled target does not prevent the channel acting as a source.
                if row.channel_status == "disabled" and row.role == "target":
                    tasks.setdefault(key, dict(is_running=False, runtime_status="disabled", runtime_label="目标已停用"))
                    continue
                if kind == "listener":
                    state = states[row.id]
                    running = state["runtime_status"] in {"running", "waiting"}
                else:
                    running = bool(row.enabled and row.status == "running" and row.id in workers)
                    state = {}
                    if not row.enabled:
                        state = dict(runtime_status="disabled", runtime_label="已停用")
                    elif row.status == "running" and not running:
                        state = dict(runtime_status="error", runtime_label="进程未运行")
                tasks[key] = {"is_running": running, **state}
    return activity


def get_channel_overview(channel_id, *, include_listener=True, include_clone=True, activity=None):
    from db.crud_clone import effective_clone_limit
    db = SessionLocal()
    try:
        channel = db.query(MyChannel).filter(MyChannel.id == channel_id).first()
        if channel is None:
            return None
        owner = channel.owner_user_id
        allowed_types = {
            task_type for task_type, allowed in (
                ("listener", include_listener), ("clone", include_clone),
            ) if allowed
        }
        links = db.query(TaskChannelLink).filter(
            TaskChannelLink.owner_user_id == owner,
            TaskChannelLink.my_channel_id == channel.id,
            TaskChannelLink.task_type.in_(allowed_types),
        ).all() if allowed_types else []
        ids_by_type = defaultdict(set)
        roles_by_task = defaultdict(set)
        values_by_task = defaultdict(set)
        for link in links:
            ids_by_type[link.task_type].add(link.task_id)
            roles_by_task[(link.task_type, link.task_id)].add(link.role)
            values_by_task[(link.task_type, link.task_id)].add(link.channel_value)

        listener_ids = ids_by_type["listener"]
        clone_ids = ids_by_type["clone"]
        listener_counts = _task_counts(
            db, ListenerSentMessage, ListenerSentMessage.listener_task_id, owner, listener_ids,
        )
        clone_counts = _task_counts(db, SentMessage, SentMessage.task_id, owner, clone_ids)
        task_rows = []
        task_bot_ids = set()
        for task_type, model, counts in (
            ("listener", ListenerTask, listener_counts),
            ("clone", CloneTask, clone_counts),
        ):
            ids = ids_by_type[task_type]
            if not ids:
                continue
            tasks = db.query(model).filter(model.id.in_(ids), model.owner_user_id == owner).all()
            for task in tasks:
                runtime = (activity or {}).get((task_type, task.id), {})
                if task_type == "listener" and task.clone_task_id and not runtime.get("is_running"):
                    continue  # Hide dormant mirrors, but expose the live listener after handoff.
                if task.bot_id:
                    task_bot_ids.add(task.bot_id)
                task_rows.append({
                    **runtime,
                    "id": task.id,
                    "type": task_type,
                    "name": task.name or f"任务 #{task.id}",
                    "roles": sorted(roles_by_task[(task_type, task.id)]),
                    "status": task.status or "unknown",
                    "enabled": bool(task.enabled),
                    "bot_id": task.bot_id,
                    "source_channel": task.source_channel,
                    "target_values": sorted(values_by_task[(task_type, task.id)]),
                    "sent_count": counts.get(task.id, 0),
                    "last_message_id": task.last_message_id if task_type == "clone" else None,
                    "clone_limit": effective_clone_limit(task) if task_type == "clone" else None,
                    "last_received_at": str(task.last_received_at or "") if task_type == "listener" else "",
                    "last_error": redact_sensitive_text(getattr(task, "last_error", "")),
                    "updated_at": str(getattr(task, "updated_at", "") or ""),
                })

        identifiers = {
            channel_identifier_key(value)
            for value in (channel.username, channel.chat_id)
            if value
        }
        identifiers.update(
            channel_identifier_key(link.channel_value)
            for link in links if link.role == "target"
        )
        bindings = [
            binding for binding in db.query(TargetBotBinding).filter(
                TargetBotBinding.owner_user_id == owner,
            ).all()
            if channel_identifier_key(binding.target_channel) in identifiers
        ]
        bot_sources = defaultdict(set)
        if channel.bot_id:
            bot_sources[channel.bot_id].add("频道关联")
        for binding in bindings:
            bot_sources[binding.bot_id].add("目标绑定" if binding.enabled else "目标绑定已停用")
        for task in task_rows:
            if task["bot_id"]:
                bot_sources[task["bot_id"]].add("任务指定")
        bot_ids = set(bot_sources) | task_bot_ids
        bots = db.query(BotAccount).filter(
            BotAccount.id.in_(bot_ids), BotAccount.owner_user_id == owner,
        ).all() if bot_ids else []
        bot_names = {bot.id: bot.name or bot.username or f"Bot #{bot.id}" for bot in bots}
        for task in task_rows:
            task["bot_name"] = bot_names.get(task["bot_id"], "") if task["bot_id"] else ""
        bot_rows = [{
            "id": bot.id,
            "name": bot_names[bot.id],
            "username": bot.username or "",
            "enabled": bool(bot.enabled),
            "sources": sorted(bot_sources[bot.id]),
        } for bot in bots]
        task_rows.sort(key=lambda row: (row["status"] not in {"error", "failed"}, row["name"].lower()))
        collections = latest_submissions_by_channel(db, [channel.id]).get(channel.id, [])
        return {
            "channel_id": channel.id,
            "tasks": task_rows,
            "bots": bot_rows,
            "collections": collections,
            "collection_status": collection_label(collections),
            "permissions": {
                "listener_tasks": include_listener,
                "clone_tasks": include_clone,
            },
        }
    finally:
        db.close()
