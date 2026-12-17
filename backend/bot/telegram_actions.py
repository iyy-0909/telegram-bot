"""Narrow, single-target operations on the selected, already connected client.

prepare() is read-only. The authenticated caller re-prepares under its account
lock and compares the entire summary before invoking the fresh commit once.
"""
import hashlib
import json
import re
import unicodedata

from telethon import functions, types, utils
from telethon.errors import InviteRequestSentError, UserNotParticipantError

from utils.redaction import redact_sensitive_text


class ActionError(ValueError):
    """Only fixed, user-facing messages may cross the API boundary."""


_HANDLE = re.compile(r"@[a-zA-Z][a-zA-Z0-9_]{2,30}[a-zA-Z0-9]")
_GRANTABLE = frozenset({"post_messages", "edit_messages", "delete_messages", "invite_users"})
_PROFILE = {"first_name": 64, "last_name": 64, "about": 140}
_CHANNEL_ACTIONS = {"join", "inspect", "edit_channel", "set_admin"}


def _check(condition, message="参数不符合此操作要求"):
    if not condition:
        raise ActionError(message)


def _text(value, maximum, *, allow_empty=False):
    _check(type(value) is str and len(value) <= maximum and (value.strip() or allow_empty))
    _check(not any(unicodedata.category(c) in {"Cc", "Cs"} and c != "\n" for c in value))
    _check(redact_sensitive_text(value) == value, "请勿在操作参数中包含凭据")
    return value.strip()


def _label(value):
    # Titles and names are untrusted Telegram data. Return no message bodies.
    value = "".join(c for c in str(value or "") if c.isprintable())
    return re.sub(r"\+?\d[\d ()-]{5,}\d", "<hidden>", redact_sensitive_text(value))[:128]


def _username(entity):
    name = "@" + (entity.username or "")
    return name if _HANDLE.fullmatch(name) else ""


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _rights(rights):
    return sorted(k for k, v in vars(rights).items() if v is True) if rights else []


def _channel(entity):
    return isinstance(entity, types.Channel) and (entity.broadcast or entity.megagroup)


def _summary(entity):
    return {
        "chat_id": str(utils.get_peer_id(entity)), "username": _username(entity),
        "title": _label(entity.title), "kind": "channel" if entity.broadcast else "supergroup",
        "creator": bool(entity.creator), "joined": not entity.left,
        "admin_rights": _rights(entity.admin_rights),
    }


async def _resolve(client, ref, *, public=False):
    _check(type(ref) is str)
    if _HANDLE.fullmatch(ref):
        entity = await client.get_entity(ref)
        _check(_channel(entity) and _username(entity).lower() == ref.lower(),
               "目标必须是匹配的公开频道或超级群")
    else:
        _check(not public and re.fullmatch(r"-100[0-9]{10}", ref), "请指定频道 @用户名或频道数字 ID")
        ident, kind = utils.resolve_id(int(ref))
        _check(kind is types.PeerChannel and ident > 0, "频道数字 ID 不正确")
        entity = await client.get_entity(types.PeerChannel(ident))
        _check(_channel(entity) and entity.id == ident, "目标频道身份不一致")
    _check(not entity.min and entity.access_hash is not None, "无法完整验证目标频道")
    return entity


async def _list(client, action, params):
    limit = params.get("limit", 20 if action == "search" else 100)
    _check(type(limit) is int and 1 <= limit <= (20 if action == "search" else 100))
    items = []
    if action == "search":
        _check(params.keys() <= {"limit", "query"})
        query = _text(params.get("query"), 100)
        found = await client(functions.contacts.SearchRequest(q=query, limit=limit))
        for chat in found.chats:
            if _channel(chat) and _username(chat):
                items.append(_summary(chat))
                if len(items) == limit:
                    break
    else:
        _check(params.keys() <= {"limit"})
        async for dialog in client.iter_dialogs(limit=None):
            chat = dialog.entity
            if _channel(chat) and not chat.left and (chat.creator or chat.admin_rights):
                items.append(_summary(chat))
                if len(items) == limit:
                    break
    return items


def _create(client, params):
    _check(params.keys() <= {"title", "about"})
    title = _text(params.get("title"), 128)
    about = _text(params.get("about", ""), 255, allow_empty=True)
    _check("\n" not in title)

    async def commit():
        result = await client(functions.channels.CreateChannelRequest(
            title=title, about=about, broadcast=True, megagroup=False,
        ))
        created = [c for c in getattr(result, "chats", ())
                   if _channel(c) and c.broadcast and c.creator and not c.left]
        _check(len(created) == 1, "已请求创建，回执不完整，请先查管理频道，勿重复创建")
        return {"status": "created", "channel": _summary(created[0])}

    return {"title": _label(title), "visibility": "private", "has_about": bool(about)}, commit


async def _profile(client, me, params):
    _check(params and params.keys() <= _PROFILE.keys())
    changes = {k: _text(v, _PROFILE[k], allow_empty=k != "first_name") for k, v in params.items()}
    _check(all("\n" not in v for k, v in changes.items() if k != "about"))
    before = {k: getattr(me, k, "") or "" for k in changes}
    if "about" in changes:
        result = await client(functions.users.GetFullUserRequest(types.InputUserSelf()))
        _check(result.full_user.id == me.id, "个人资料与账号身份不一致")
        before["about"] = result.full_user.about or ""
    _check(changes != before, "个人资料没有变化")

    async def commit():
        result = await client(functions.account.UpdateProfileRequest(**changes))
        _check(getattr(result, "id", None) == me.id, "请核实个人资料修改结果，勿重复提交")
        return {"status": "updated", "telegram_user_id": str(me.id), "fields": sorted(changes)}

    return {"fields": sorted(changes), "previous_digest": _digest(before)}, commit


def _join(client, channel):
    _check(channel.left, "已经加入该频道或超级群")

    async def commit():
        try:
            result = await client(functions.channels.JoinChannelRequest(channel))
        except InviteRequestSentError:
            return {"status": "requested", "chat_id": str(utils.get_peer_id(channel))}
        _check(any(_channel(c) and c.id == channel.id and not c.left
                   for c in getattr(result, "chats", ())), "已请求加入，请核实结果，勿重复提交")
        return {"status": "joined", "chat_id": str(utils.get_peer_id(channel))}

    return {"requires_approval": bool(channel.join_request)}, commit


async def _edit(client, channel, params):
    _check(not channel.left and (channel.creator or getattr(channel.admin_rights, "change_info", False)),
           "当前账号没有修改频道资料的权限")
    _check(len(params) == 2 and params.keys() <= {"channel", "title", "about", "username"})
    detail = {}
    if "title" in params:
        title = _text(params["title"], 128)
        _check("\n" not in title and channel.title != title, "请提供不同的单行标题")
        request = functions.channels.EditTitleRequest(channel, title)
        detail.update(field="title", title=_label(title), previous_digest=_digest(channel.title))
    elif "about" in params:
        about = _text(params["about"], 255, allow_empty=True)
        result = await client(functions.channels.GetFullChannelRequest(channel))
        _check(result.full_chat.id == channel.id, "频道身份不一致")
        previous = result.full_chat.about or ""
        _check(about != previous, "频道简介没有变化")
        request = functions.messages.EditChatAboutRequest(channel, about)
        detail.update(field="about", previous_digest=_digest(previous), clear=not about)
    else:
        name = params["username"]
        _check(channel.creator, "仅频道创建者可更改公开用户名")
        _check(type(name) is str and _HANDLE.fullmatch(name) and len(name) >= 6,
               "请提供新的公开 @用户名")
        _check(name.lower() != _username(channel).lower(), "公开用户名没有变化")
        request = functions.channels.UpdateUsernameRequest(channel, name[1:])
        detail.update(field="username", new_username=name, visibility="public")

    async def commit():
        result = await client(request)
        _check(result is not None and result is not False, "请核实频道修改结果，勿重复提交")
        return {"status": "updated", "chat_id": str(utils.get_peer_id(channel)), "field": detail["field"]}

    return detail, commit


async def _admin(client, me, channel, params):
    _check(channel.broadcast and channel.creator and not channel.left, "仅可管理自己创建的广播频道")
    _check(params.keys() == {"channel", "user", "rights"})
    name, rights = params["user"], params["rights"]
    _check(type(name) is str and _HANDLE.fullmatch(name), "请指定成员的公开 @用户名")
    _check(type(rights) is list and len(rights) <= len(_GRANTABLE)
           and all(type(k) is str and k in _GRANTABLE for k in rights)
           and len(set(rights)) == len(rights), "管理员权限不在允许范围内或有重复")
    user = await client.get_entity(name)
    _check(isinstance(user, types.User) and user.id != me.id and not user.deleted
           and not user.is_self and not user.min and user.access_hash is not None
           and _username(user).lower() == name.lower(), "无法核对指定成员身份")
    try:
        result = await client(functions.channels.GetParticipantRequest(channel, user))
    except UserNotParticipantError:
        raise ActionError("仅允许操作已加入该频道的成员") from None
    member = result.participant
    _check(isinstance(member, (types.ChannelParticipant, types.ChannelParticipantAdmin))
           and member.user_id == user.id, "仅允许操作指定频道的现有普通成员或管理员")
    current = _rights(getattr(member, "admin_rights", None))
    desired = sorted(rights)
    _check(desired != current, "成员权限没有变化")
    rank = getattr(member, "rank", None) or ""
    detail = {"member_id": str(user.id), "member_username": _username(user),
              "is_bot": bool(user.bot), "previous_rights": current, "rights": desired,
              "change": "replace" if desired else "revoke", "rank_digest": _digest(rank)}

    async def commit():
        result = await client(functions.channels.EditAdminRequest(
            channel=channel, user_id=user, admin_rights=types.ChatAdminRights(**{k: True for k in desired}),
            rank=rank if desired else "",
        ))
        _check(result is not None and result is not False, "请核实管理员修改结果，勿重复提交")
        return {"status": "updated", "chat_id": str(utils.get_peer_id(channel)),
                "member_id": str(user.id), "rights": desired}

    return detail, commit


async def prepare(client, me, action: str, params: dict):
    _check(type(action) is str and type(params) is dict)
    _check(isinstance(me, types.User) and not me.bot and not me.deleted and me.id > 0,
           "需要已登录的用户账号")
    summary = {"action": action, "telegram_user_id": str(me.id), "username": _username(me)}
    if action == "status":
        _check(not params)
        return summary, None
    if action in ("search", "dialogs"):
        return {**summary, "items": await _list(client, action, params)}, None
    if action == "create_channel":
        detail, commit = _create(client, params)
    elif action == "edit_profile":
        detail, commit = await _profile(client, me, params)
    else:
        _check(action in _CHANNEL_ACTIONS, "不支持该用户号操作")
        if action in ("inspect", "join"):
            _check(params.keys() == {"channel"})
        channel = await _resolve(client, params.get("channel"), public=action == "join")
        summary["channel"] = _summary(channel)
        if action == "inspect":
            return summary, None
        if action == "join":
            detail, commit = _join(client, channel)
        elif action == "edit_channel":
            detail, commit = await _edit(client, channel, params)
        else:
            detail, commit = await _admin(client, me, channel, params)
    return {**summary, **detail, "parameters_digest": _digest(params)}, commit
