import re
from typing import Any, Iterable


from bot.channel_utils import channel_identifier_key


MESSAGE_LINK = re.compile(
    r"(?:(?:https?://)?(?:t\.me|telegram\.me)/(?:(?:s/)?([a-z][a-z0-9_]{3,31})"
    r"|c/([1-9][0-9]{0,13}))|@([a-z][a-z0-9_]{3,31}))/"
    r"([1-9][0-9]{0,9})/?(?:\?(?:single|t=[0-9]+|embed=1)(?:&(?:single|t=[0-9]+|embed=1))*)?",
    re.IGNORECASE | re.ASCII,
)


def album_source_ids(source):
    """Bound each ID by delimiters for exact lookup, even in non-contiguous albums."""
    if not isinstance(source, (tuple, list)):
        return ""
    ids = [str(msg.id) for msg in source if getattr(msg, "id", None)]
    return "," + ",".join(ids) + "," if ids else ""


def _parse_endpoint(value):
    match = MESSAGE_LINK.fullmatch(value.strip())
    if not match or int(match[4]) > 2147483647:
        raise ValueError("请输入具体的 Telegram 频道帖子链接")
    channel = "-100" + match[2] if match[2] else "@" + (match[1] or match[3]).casefold()
    return channel, int(match[4])


def parse_message_url(value: str):
    return _parse_endpoint(value)[1] if (value or "").strip() else None


def _known_alias(source, linked, owner_user_id, db):
    """A username and a private post ID need a verified, unambiguous local binding."""
    if not owner_user_id or {source[:1], linked[:1]} != {"@", "-"}:
        return False
    from sqlalchemy import func
    from db.database import SessionLocal
    from db.models import AccountManagedChannel, MyChannel

    if db is None:
        with SessionLocal() as session:
            return _known_alias(source, linked, owner_user_id, session)
    name, peer = (source, linked) if source.startswith("@") else (linked, source)
    peers = set()
    for model, verified in (
        (AccountManagedChannel, AccountManagedChannel.active.is_(True)),
        (MyChannel, MyChannel.last_check_at.isnot(None) & (func.coalesce(MyChannel.last_error, "") == "")),
    ):
        rows = db.query(model.chat_id).filter(
            model.owner_user_id == owner_user_id, verified,
            func.lower(model.username).in_([name, name[1:]]),
        )
        peers.update(str(row.chat_id) for row in rows if row.chat_id)
    return peers == {peer}


def validate_message_range(source, start_url, end_url, *, owner_user_id=None, db=None):
    source = channel_identifier_key(source)
    bounds = []
    for label, raw in (("开始", start_url), ("结束", end_url)):
        if not (raw or "").strip():
            bounds.append(None)
            continue
        try:
            channel, mid = _parse_endpoint(raw)
        except ValueError as exc:
            raise ValueError(f"{label}内容链接无效，请粘贴源频道的帖子链接") from exc
        if channel != source and not _known_alias(source, channel, owner_user_id, db):
            raise ValueError(f"{label}内容链接与源频道不一致或无法核实，请使用同一频道的链接")
        bounds.append(mid)
    start, end = bounds
    if start and end and start > end:
        raise ValueError("开始内容链接的消息编号不能大于结束内容链接")
    return start, end


async def resolve_range_source(client, task):
    """Pin a mixed public/private range to its current Telegram channel before reading posts."""
    identifiers = {channel_identifier_key(task.source_channel)}
    for field in ("start_message_url", "end_message_url"):
        raw = getattr(task, field, "") or ""
        if raw.strip():
            identifiers.add(_parse_endpoint(raw)[0])
    if len(identifiers) == 1:
        return task.source_channel

    # The owner-scoped mapping was checked during range validation. A username
    # can have changed since the last sync. Resolve it afresh, not from cache.
    from telethon import types

    names = {key for key in identifiers if key.startswith("@")}
    peers = identifiers - names
    if not names or len(peers) != 1:
        raise ValueError("无法确认范围链接与源频道的对应关系，请重新核对链接")
    for name in names:
        try:
            channel = await client.get_entity(name)
        except Exception as exc:
            raise ValueError("无法核实源频道的当前编号，请检查采集账号及频道链接") from exc
        if not isinstance(channel, types.Channel) or f"-100{channel.id}" not in peers:
            raise ValueError("频道用户名对应的编号已变化，请重新核对源频道与起止链接")
    return channel


def build_message_url(channel: str, message_id: int):
    try:
        message_id = int(message_id)
    except (TypeError, ValueError):
        return None

    if message_id < 1:
        return None

    value = (channel or "").strip()

    if not value:
        return None

    if value.startswith("@"):
        return f"https://t.me/{value[1:]}/{message_id}"

    if value.startswith("-100") and value[4:].isdigit():
        return f"https://t.me/c/{value[4:]}/{message_id}"

    if value.startswith("https://t.me/") or value.startswith("http://t.me/"):
        path = value.split("t.me/", 1)[1].strip("/")
        parts = [part for part in path.split("/") if part]

        if len(parts) >= 2 and parts[0] == "c" and parts[1].isdigit():
            return f"https://t.me/c/{parts[1]}/{message_id}"

        if parts and parts[0] != "c":
            return f"https://t.me/{parts[0]}/{message_id}"

    if value.startswith("t.me/"):
        path = value.split("t.me/", 1)[1].strip("/")
        parts = [part for part in path.split("/") if part]

        if len(parts) >= 2 and parts[0] == "c" and parts[1].isdigit():
            return f"https://t.me/c/{parts[1]}/{message_id}"

        if parts and parts[0] != "c":
            return f"https://t.me/{parts[0]}/{message_id}"

    if re.fullmatch(r"[A-Za-z0-9_]{5,}", value):
        return f"https://t.me/{value}/{message_id}"

    return None


def extract_message_ids(bot_api_result: Any):
    ids = []

    def visit(value):
        if isinstance(value, dict):
            if isinstance(value.get("message_id"), int):
                ids.append(value["message_id"])

            for item in value.values():
                visit(item)

        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(bot_api_result)

    return ids


def build_message_urls(channel: str, message_ids: Iterable[int]):
    return [
        build_message_url(channel, message_id)
        for message_id in message_ids
        if build_message_url(channel, message_id)
    ]
