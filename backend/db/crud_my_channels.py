from datetime import datetime

from sqlalchemy import or_

from db.crud_bot import normalize_target_channel
from db.database import SessionLocal
from db.channel_overview import (
    channel_task_references, collection_label, delete_channel_links, is_collected, latest_submissions_by_channel, reconcile_owner_tasks,
)
from db.channel_activity import activity_fields
from db.models import BotAccount, MyChannel
from db.search_utils import build_channel_search_terms
from utils.redaction import redact_sensitive_text


def normalize_username(value):
    text = (value or "").strip()

    if not text:
        return ""

    normalized = normalize_target_channel(text)

    if normalized.startswith("@"):
        return normalized

    if normalized.startswith("-100"):
        return ""

    if "t.me/" in normalized.lower() or normalized.lower().startswith(("http://", "https://")):
        return ""

    return f"@{normalized.lower()}"


def normalize_channel_data(data):
    username = normalize_username(data.get("username"))
    chat_id = str(data.get("chat_id") or "").strip()

    if not username and not chat_id:
        raise ValueError("username 和 chat_id 至少填写一个")

    return {
        "title": (data.get("title") or "").strip(),
        "username": username,
        "chat_id": chat_id,
        "channel_type": (data.get("channel_type") or "").strip(),
        "group_name": (data.get("group_name") or "").strip(),
        "tags": data.get("tags") or "[]",
        "bot_id": data.get("bot_id"),
        "status": data.get("status") or "enabled",
        "delivery_status": (data.get("delivery_status") or "").strip(),
        "collection_status": (data.get("collection_status") or "").strip(),
        "is_default": bool(data.get("is_default", False)),
        "remark": data.get("remark") or "",
    }


def channel_to_target(channel):
    return channel.username or channel.chat_id or ""


def channel_bots(channels):
    ids = {channel.bot_id for channel in channels if channel.bot_id}
    if not ids:
        return {}
    with SessionLocal() as db:
        rows = db.query(
            BotAccount.owner_user_id, BotAccount.id, BotAccount.name, BotAccount.username, BotAccount.bot_link,
        ).filter(BotAccount.id.in_(ids)).all()
        return {(row.owner_user_id, row.id): row for row in rows}


def list_channel_options(bot_id=None):
    with SessionLocal() as db:
        query = db.query(
            MyChannel.id, MyChannel.title, MyChannel.username, MyChannel.chat_id,
            MyChannel.group_name, MyChannel.status, MyChannel.bot_id, BotAccount.name.label("bot_name"),
        ).select_from(MyChannel).outerjoin(
            BotAccount, (MyChannel.bot_id == BotAccount.id) &
            (MyChannel.owner_user_id == BotAccount.owner_user_id),
        )
        if bot_id is not None:
            query = query.filter(MyChannel.bot_id == bot_id)
        return [
            {**row._asdict(), "bot_name": row.bot_name or "", "target_value": channel_to_target(row)}
            for row in query.order_by(MyChannel.id.desc())
        ]


def my_channel_to_dict(channel, collection_status_override=None, *, bots=None):
    if bots is None:
        bots = channel_bots([channel])
    bot = bots.get((channel.owner_user_id, channel.bot_id))

    return {
        "id": channel.id,
        "title": channel.title or "",
        "username": channel.username or "",
        "chat_id": channel.chat_id or "",
        "channel_type": channel.channel_type or "",
        "group_name": channel.group_name or "",
        "tags": channel.tags or "[]",
        "bot_id": channel.bot_id,
        "bot_name": (bot.name or "") if bot else "",
        "bot_username": (bot.username or "") if bot else "",
        "bot_link": (bot.bot_link or "") if bot else "",
        "status": channel.status or "enabled",
        "clone_status": getattr(channel, "clone_status", "") or "",
        "delivery_status": getattr(channel, "delivery_status", "") or "",
        "collection_status": (
            collection_status_override
            if collection_status_override is not None
            else (getattr(channel, "collection_status", "") or "")
        ),
        "is_default": bool(channel.is_default),
        "remark": channel.remark or "",
        "bot_is_member": bool(channel.bot_is_member),
        "bot_is_admin": bool(channel.bot_is_admin),
        "can_post_messages": bool(channel.can_post_messages),
        "can_edit_messages": bool(channel.can_edit_messages),
        "can_delete_messages": bool(channel.can_delete_messages),
        "can_manage_topics": bool(channel.can_manage_topics),
        "member_count": getattr(channel, "member_count", None),
        "can_view_member_count": bool(getattr(channel, "can_view_member_count", False)),
        "creator_user_id": getattr(channel, "creator_user_id", "") or "",
        "creator_username": getattr(channel, "creator_username", "") or "",
        "creator_name": getattr(channel, "creator_name", "") or "",
        "can_view_creator": bool(getattr(channel, "can_view_creator", False)),
        "last_check_at": str(channel.last_check_at) if channel.last_check_at else "",
        **activity_fields(getattr(channel, "last_content_at", None)),
        "last_error": redact_sensitive_text(channel.last_error),
        "created_at": str(channel.created_at) if channel.created_at else "",
        "updated_at": str(channel.updated_at) if channel.updated_at else "",
        "target_value": channel_to_target(channel),
    }


def list_my_channels(keyword="", status="", group_name="", bot_id=None):
    db = SessionLocal()

    try:
        query = db.query(MyChannel)

        terms = build_channel_search_terms(keyword)
        if terms:
            fields = (
                MyChannel.title,
                MyChannel.username,
                MyChannel.chat_id,
            )
            query = query.filter(
                or_(
                    *[
                        field.like(f"%{term}%")
                        for term in terms
                        for field in fields
                    ]
                )
            )

        if status:
            query = query.filter(MyChannel.status == status)

        if group_name:
            query = query.filter(MyChannel.group_name == group_name)

        if bot_id:
            query = query.filter(MyChannel.bot_id == int(bot_id))

        return query.order_by(MyChannel.id.desc()).all()
    finally:
        db.close()


def get_channel_collections(channel_ids):
    ids = [int(channel_id) for channel_id in (channel_ids or []) if channel_id]
    with SessionLocal() as db:
        by_channel = latest_submissions_by_channel(db, ids)
    fields = ("search_bot_id", "username", "account_id", "account_username", "telegram_user_id")
    result = {}
    for channel_id in ids:
        records = by_channel.get(channel_id, [])
        result[channel_id] = {
            "collection_status": collection_label(records),
            "collected_bots": [
                {key: item[key] for key in fields} for item in records if is_collected(item)
            ],
        }
    return result


def get_channel_collection_status_map(channel_ids):
    return {key: value["collection_status"] for key, value in get_channel_collections(channel_ids).items()}


def get_my_channel(channel_id):
    db = SessionLocal()

    try:
        return db.query(MyChannel).filter(MyChannel.id == channel_id).first()
    finally:
        db.close()


def find_duplicate(db, username="", chat_id="", exclude_id=None):
    filters = []

    if username:
        filters.append(MyChannel.username == username)

    if chat_id:
        filters.append(MyChannel.chat_id == chat_id)

    if not filters:
        return None

    query = db.query(MyChannel).filter(or_(*filters))

    if exclude_id:
        query = query.filter(MyChannel.id != exclude_id)

    return query.first()


def create_my_channel(data):
    normalized = normalize_channel_data(data)
    db = SessionLocal()

    try:
        duplicate = find_duplicate(
            db,
            normalized["username"],
            normalized["chat_id"],
        )

        if duplicate:
            raise ValueError("频道 username 或 chat_id 已存在")

        channel = MyChannel(**normalized)
        now = datetime.utcnow()
        channel.created_at = now
        channel.updated_at = now
        db.add(channel)
        db.flush()
        reconcile_owner_tasks(db, channel.owner_user_id)
        db.commit()
        db.refresh(channel)
        return channel
    finally:
        db.close()


def update_my_channel(channel_id, data):
    db = SessionLocal()

    try:
        channel = db.query(MyChannel).filter(MyChannel.id == channel_id).first()

        if not channel:
            return None

        identity = channel.chat_id, channel.username
        merged = my_channel_to_dict(channel)
        merged.update(data or {})
        normalized = normalize_channel_data(merged)
        duplicate = find_duplicate(
            db,
            normalized["username"],
            normalized["chat_id"],
            exclude_id=channel_id,
        )

        if duplicate:
            raise ValueError("频道 username 或 chat_id 已存在")

        for key, value in normalized.items():
            setattr(channel, key, value)

        channel.updated_at = datetime.utcnow()
        if identity != (channel.chat_id, channel.username):
            # A check on the old peer cannot verify this new username/id pair.
            channel.last_check_at = None
            reconcile_owner_tasks(db, channel.owner_user_id)
        db.commit()
        db.refresh(channel)
        return channel
    finally:
        db.close()


def delete_my_channel(channel_id):
    db = SessionLocal()

    try:
        channel = db.query(MyChannel).filter(MyChannel.id == channel_id).first()

        if not channel:
            return False

        references = channel_task_references(db, channel)
        if references:
            summary = "、".join(references[:5])
            raise ValueError(f"该频道仍关联 {len(references)} 个任务（{summary}），请先解除关联，或改为停用频道")
        delete_channel_links(db, channel)
        db.delete(channel)
        db.commit()
        return True
    finally:
        db.close()


def set_my_channel_check_result(
    channel_id,
    data,
    fill_empty_only_fields=None,
    preserve_disabled_status=True,
):
    db = SessionLocal()
    fill_empty_only_fields = set(fill_empty_only_fields or [])

    try:
        channel = db.query(MyChannel).filter(MyChannel.id == channel_id).first()

        if not channel:
            return None

        for key, value in (data or {}).items():
            if not hasattr(channel, key):
                continue

            current_value = getattr(channel, key)
            if key in fill_empty_only_fields and current_value not in (None, ""):
                continue
            if key == "status" and preserve_disabled_status and current_value == "disabled":
                continue
            if key == "last_error":
                value = redact_sensitive_text(value)

            setattr(channel, key, value)

        channel.last_check_at = datetime.utcnow()
        channel.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(channel)
        return channel
    finally:
        db.close()


def update_my_channel_clone_status(
    targets,
    source_channel,
    status_text=None,
    owner_user_id=None,
):
    normalized_targets = []

    for target in targets or []:
        normalized = normalize_target_channel(target)

        if normalized:
            normalized_targets.append(normalized)

    if not normalized_targets:
        return 0

    clone_status = status_text or f"完成-源频道{source_channel}"
    db = SessionLocal()

    try:
        count = 0

        for target in normalized_targets:
            username = normalize_username(target) if target.startswith("@") else ""
            chat_id = target if target.startswith("-100") else ""

            filters = []
            if username:
                filters.append(MyChannel.username == username)
            if chat_id:
                filters.append(MyChannel.chat_id == chat_id)

            if not filters:
                continue

            query = db.query(MyChannel).filter(or_(*filters))
            if owner_user_id not in (None, ""):
                query = query.filter(MyChannel.owner_user_id == int(owner_user_id))
            updated = (
                query
                .update(
                    {
                        MyChannel.clone_status: clone_status,
                        MyChannel.updated_at: datetime.utcnow(),
                    },
                    synchronize_session=False,
                )
            )
            count += updated

        db.commit()
        return count
    finally:
        db.close()


def upsert_my_channel_from_target(target, bot_id=None, group_name="迁移导入"):
    normalized = normalize_target_channel(target)

    if not normalized:
        return None

    username = normalize_username(normalized) if normalized.startswith("@") else ""
    chat_id = normalized if normalized.startswith("-100") else ""
    db = SessionLocal()

    try:
        duplicate = find_duplicate(db, username, chat_id)

        if duplicate:
            return duplicate

        channel = MyChannel(
            title=username or chat_id,
            username=username,
            chat_id=chat_id,
            group_name=group_name,
            bot_id=bot_id,
            status="enabled",
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.add(channel)
        db.commit()
        db.refresh(channel)
        return channel
    finally:
        db.close()
