"""Customer-owned scheduled posts. Persist UTC instants independently of the host timezone."""
from datetime import datetime, timedelta
import re
from urllib.parse import urlsplit

from sqlalchemy import and_

from auth.runtime_access import owner_has_runtime_access
from bot.entity_formatter import utf16_len
from bot.logger import logger
from bot.scheduled_video import remove_video, store_video, video_path
from db import scheduled_clone_config as clones
from db.crud_bot import normalize_target_channel
from db.crud_users import lock_access_changes
from db.database import SessionLocal
from db.models import BotAccount, MyChannel, ScheduledTask
from db.scheduled_request import ScheduledRequest, bot_binding, digest, revision, target_binding


BEIJING = timedelta(hours=8)
DAY = timedelta(days=1)
DEFAULT_WINDOW = timedelta(minutes=10)


class TaskBusy(ValueError):
    pass


class TaskConflict(TaskBusy):
    def __init__(self, kind, message):
        self.kind = kind
        super().__init__(message)


class TaskAccessChanged(PermissionError):
    pass


class AllTargetsDisabled(ValueError):
    """The saved identities still match, but no destination can receive this occurrence."""

    def __init__(self):
        super().__init__("目标频道均已停用，未发送。请在「我的频道」启用后再恢复任务。")


def _local_text(utc):
    return (utc + BEIJING).isoformat(sep=" ", timespec="seconds") if utc else None


def repeat_period(repeat, interval_minutes):
    if repeat == "interval":
        if type(interval_minutes) is not int or not 1 <= interval_minutes <= 2147483647:
            raise ValueError("请填写发送间隔，最短 1 分钟")
        return timedelta(minutes=interval_minutes)
    if interval_minutes is not None:
        raise ValueError("仅固定间隔任务可设置发送间隔")
    return DAY if repeat == "daily" else None


def next_run(schedule_date, send_time, repeat, now, interval_minutes=None):
    """Calculate the first future occurrence on create, edit or resume."""
    try:
        wall = f"{schedule_date} {send_time}"
        start = datetime.strptime(wall, "%Y-%m-%d %H:%M")
        if start.strftime("%Y-%m-%d %H:%M") != wall or start.year == 9999:
            raise ValueError
        first = start - BEIJING
    except (ValueError, OverflowError):
        raise ValueError("请填写有效的发送日期和时间") from None
    period = repeat_period(repeat, interval_minutes)
    if period is None:
        if first <= now:
            raise ValueError("单次任务需要选择未来的发送时间，请重新设置")
        return first
    start = first if first > now else first + ((now - first) // period + 1) * period
    if start > datetime.max - period - BEIJING:
        raise ValueError("下次发送超出日期范围，请缩短间隔")
    return start


def window_length(task):
    if not task.end_time:
        return DEFAULT_WINDOW
    return datetime.strptime(task.end_time, "%H:%M") - datetime.strptime(task.send_time, "%H:%M")


def _valid_url(url):
    if not url or len(url) > 2048 or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        return False
    try:
        parsed = urlsplit(url)
        return (
            parsed.scheme in {"http", "https", "tg"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.port != 0  # accessing .port also checks the range and syntax
        )
    except ValueError:
        return False


def _validate(values, *, has_video=False):
    if values.get("clone") and (has_video or values.get("remove_video")):
        raise ValueError("单条克隆不能使用定时视频附件")
    if values.get("send_now"):
        if not values.get("clone") or values["repeat"] != "once" or not values["enabled"]:
            raise ValueError("立即发送仅适用于已启用的单次克隆")
        if any(values.get(k) is not None for k in ("schedule_date", "send_time", "end_time", "interval_minutes")):
            raise ValueError("立即发送无需设置日期、时间或间隔")
    elif not values.get("schedule_date") or not values.get("send_time"):
        raise ValueError("请填写有效的发送日期和时间")
    if values.get("clone"):
        if values["content"]:
            raise ValueError("单条克隆请只填写源链接")
    else:
        limit = 1024 if has_video else 4096
        if not values["content"].strip() or utf16_len(values["content"]) > limit:
            raise ValueError(f"请输入 1 至 {limit} 个字符的消息内容")
    end = values["end_time"]
    if values["repeat"] == "interval" and end is not None:
        raise ValueError("固定间隔任务不能设置每日补发截止时间")
    if end is not None and (
        not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", end) or end <= values["send_time"]
    ):
        raise ValueError("截止时间必须晚于当天的发送时间")
    if len(values["buttons"]) > 8:
        raise ValueError("最多添加 8 个底部按钮")
    for i, button in enumerate(values["buttons"], 1):
        title, url = button["text"].strip(), button["url"].strip()
        if not title or len(title) > 64 or re.search(r"[\x00-\x1f\x7f]", title):
            raise ValueError(f"第 {i} 个按钮的文字须为 1 至 64 个字符，不能换行")
        if not _valid_url(url):
            raise ValueError(f"第 {i} 个按钮需要有效的 https://、http:// 或 tg:// 链接")
        button.update(text=title, url=url)


def _channels(db, owner):
    return db.query(MyChannel, BotAccount).outerjoin(BotAccount, and_(
        BotAccount.id == MyChannel.bot_id, BotAccount.owner_user_id == owner,
    )).filter(MyChannel.owner_user_id == owner)


def _usable(channel, bot, *, allow_disabled=False):
    if not channel or not (channel.chat_id or channel.username):
        return False
    if channel.status != "enabled" and not (allow_disabled and channel.status == "disabled"):
        return False
    # Membership is required only for a destination that will actually receive
    # the post. A disabled channel still needs its original, owner-scoped Bot.
    if channel.status == "enabled" and channel.last_check_at and (
        not channel.bot_is_member or (channel.channel_type == "channel" and not channel.can_post_messages)
    ):
        return False
    return bool(bot and bot.enabled and (bot.token or "").strip())


def resolve_target(db, owner, channel_id, expected=None):
    channel, bot = _channels(db, owner).filter(MyChannel.id == channel_id).first() or (None, None)
    return _checked_target(channel, bot, expected)


def _checked_target(channel, bot, expected=None, *, allow_disabled=False):
    if not _usable(channel, bot, allow_disabled=allow_disabled):
        raise ValueError("请在「我的频道」启用目标频道，并绑定可发帖的分发 Bot")
    # Prefer stable numeric IDs. Do not silently redirect an alarm after a channel edit.
    target = normalize_target_channel(channel.chat_id or channel.username)
    if expected and expected != target:
        raise ValueError("目标频道标识已改变，请编辑任务并重新确认频道")
    return channel, bot, target


def _destinations(db, owner, first, config, *, allow_disabled=False):
    ids = [first, *(config or {}).get("additional_channel_ids", [])]
    channels = {c.id: (c, b) for c, b in _channels(db, owner).filter(MyChannel.id.in_(ids))}
    selected = [_checked_target(*channels.get(i, (None, None)), allow_disabled=allow_disabled) for i in ids]
    override = None
    if (config or {}).get("bot_id"):
        bot = db.query(BotAccount).filter_by(id=config["bot_id"], owner_user_id=owner, enabled=True).first()
        if not bot or not (bot.token or "").strip():
            raise ValueError("指定的分发 Bot 不可用，请重新选择")
        override = bot_binding(bot)
    return selected, [target_binding(*row) for row in selected], override


def _preview_destinations(db, owner, values):
    config = values.get("clone") or {}
    try:
        selected, bindings, override = _destinations(db, owner, values["my_channel_id"], config)
    except ValueError as exc:
        if (len(values.get("target_bindings") or []) != 1 + len(config.get("additional_channel_ids", []))
                or (config.get("bot_id") and not values.get("bot_binding"))):
            raise
        raise TaskConflict("destination", "目标频道或发送 Bot 已不可用，请重新选择。") from exc
    if values.get("target_bindings") != bindings or values.get("bot_binding") != override:
        raise TaskConflict("destination", "目标频道或发送 Bot 已变化，请重新选择并核对后再保存。")
    return selected, digest(bindings, override)


def verify_delivery_binding(db, task, *, allow_disabled=False):
    # Existing tasks have no preview version. Keep their saved-target checks
    # and pin the complete sending identity on their next confirmed edit.
    if not task.delivery_binding and not allow_disabled:
        return
    selected, bindings, override = _destinations(
        db, task.owner_user_id, task.my_channel_id, (task.clone_config or {}).get("settings"),
        allow_disabled=allow_disabled,
    )
    if task.delivery_binding and task.delivery_binding != digest(bindings, override):
        raise ValueError("目标频道或发送 Bot 已变化，请编辑任务并重新确认")
    return selected


def _serialize(task, channel):
    return {
        "id": task.id, "my_channel_id": task.my_channel_id, "revision": revision(task),
        "channel_title": (channel.title if channel else "") or task.target_channel,
        "clone": task.clone_config["settings"] if task.clone_config else None,
        "send_now": bool(task.clone_config and task.clone_config.get("send_now")),
        "content": task.content, "buttons": task.buttons,
        "video": {key: task.video[key] for key in ("name", "size")} if task.video is not None else None,
        "content_is_html": bool(task.content_is_html),
        "schedule_date": task.schedule_date, "repeat": task.repeat, "interval_minutes": task.interval_minutes,
        "send_time": task.send_time, "end_time": task.end_time,
        "enabled": task.status in {"pending", "sending"}, "status": task.status,
        "next_run_at": _local_text(task.next_run_at), "last_run_at": _local_text(task.last_run_at),
        "last_status": task.last_status, "last_error": task.last_error,
        "last_message_id": task.last_message_id,
        "last_media_result": (task.clone_config or {}).get("last_media_result", ""),
        "last_target_results": (task.clone_config or {}).get("last_target_results", []),
    }


def clone_options(owner):
    with SessionLocal() as db:
        return clones.get_options(db, owner)


def validate_clone(db, task, now=None, *, require_enabled=True):
    """Always check the full saved route, including any temporarily disabled destinations."""
    config = task.clone_config["settings"]
    override = clones.validate_resources(db, task.owner_user_id, config, now)
    selected = verify_delivery_binding(db, task, allow_disabled=True)
    targets = [target for _, _, target in selected]
    if targets != task.clone_config["targets"] or targets[0] != task.target_channel:
        raise ValueError("目标频道标识已改变，请编辑任务并重新确认频道")
    if require_enabled and not any(channel.status == "enabled" for channel, _, _ in selected):
        raise AllTargetsDisabled()
    return selected, override


def list_tasks(owner):
    with SessionLocal() as db:
        channels = {}
        options = []
        for channel, bot in _channels(db, owner).order_by(MyChannel.id.desc()):
            channels[channel.id] = channel
            if _usable(channel, bot):
                target = normalize_target_channel(channel.chat_id or channel.username)
                options.append({
                    "id": channel.id, "title": channel.title, "username": channel.username,
                    "chat_id": channel.chat_id, "group_name": channel.group_name,
                    "status": channel.status, "bot_id": bot.id, "bot_name": bot.name,
                    "bot_username": bot.username, "binding": target_binding(channel, bot, target),
                })
        tasks = db.query(ScheduledTask).filter_by(owner_user_id=owner).order_by(ScheduledTask.id.desc())
        # Both sources share this endpoint. A scheduling grant alone must not expose clone settings.
        can_clone = owner_has_runtime_access(owner, "clone_tasks", db=db)
        items = [_serialize(t, channels.get(t.my_channel_id)) for t in tasks if can_clone or not t.clone_config]
        return {"items": items, "channels": options, "request_scope": digest("scheduled", owner)}


def _editable_task(db, owner, task_id):
    task = db.query(ScheduledTask).filter_by(id=task_id, owner_user_id=owner).with_for_update().first()
    if not task or (task.clone_config and not owner_has_runtime_access(owner, "clone_tasks", db=db)):
        raise LookupError("未找到定时任务")
    if task.status == "sending":
        raise TaskBusy("任务正在发送，请稍后刷新再操作")
    return task


def _locked_task(db, owner, task_id, now=None):
    # The caller already holds lock_access_changes, including during receipt lookup.
    task = _editable_task(db, owner, task_id) if task_id is not None else ScheduledTask(owner_user_id=owner)
    # Uploads and MP4 checks can outlast a plan change. Recheck before any write.
    if not owner_has_runtime_access(owner, "scheduled_tasks", db=db, now=now):
        raise TaskAccessChanged("定时任务权限已变更，请刷新后重试")
    return task


def _assert_revision(task, expected):
    if expected != revision(task):
        raise TaskConflict("revision", "任务已更新，未保存本次修改。请核对最新状态后再保存。")


def _merge_changes(task, changes):
    _assert_revision(task, changes.get("revision"))
    values = {key: getattr(task, key) for key in (
        "my_channel_id", "content", "content_is_html", "buttons", "repeat",
        "interval_minutes", "schedule_date", "send_time", "end_time",
    )}
    values["clone"] = (task.clone_config or {}).get("settings")
    values["enabled"] = task.status == "pending"
    if changes.get("send_now"):
        values.update(schedule_date=None, send_time=None, end_time=None, interval_minutes=None)
    elif changes.get("repeat", task.repeat) != "interval":
        values["interval_minutes"] = None
    values.update(changes)
    if not values["my_channel_id"] or not values["repeat"]:
        raise ValueError("请选择目标频道和发送频率")
    if bool(task.clone_config) != bool(values["clone"]):
        raise ValueError("已保存的任务不能切换内容来源，请新建任务")
    return values


def _receipt(db, owner, request_id, fingerprint=None):
    if not all(owner_has_runtime_access(owner, feature, db=db)
               for feature in ("scheduled_tasks", "clone_tasks")):
        raise TaskAccessChanged("单条克隆权限已变更，请刷新后重试")
    row = db.query(ScheduledRequest).filter_by(owner_user_id=owner, request_id=request_id).first()
    if not row:
        return None
    if fingerprint is not None and row.fingerprint != fingerprint:
        raise TaskConflict("request", "本次确认已用于其他内容，请先核对原任务。")
    task = db.query(ScheduledTask).filter_by(owner_user_id=owner, id=row.task_id).first()
    # SQLite legacy timestamps can omit the fractional part. Compare decoded dates.
    if not task or task.created_at != row.task_created_at:
        raise TaskConflict("deleted", "本次确认的任务已删除，不会重新发送。")
    channel = db.query(MyChannel).filter_by(owner_user_id=owner, id=task.my_channel_id).first()
    return _serialize(task, channel)


def request_receipt(owner, request_id):
    with SessionLocal() as db:
        return _receipt(db, owner, request_id)


def _schedule(task, send_now, now):
    if send_now:
        # Use the same atomic claim and receipt flow as a timed one-off clone.
        local = now + BEIJING
        task.schedule_date = local.strftime("%Y-%m-%d")
        task.send_time = local.strftime("%H:%M")
        return now
    return next_run(task.schedule_date, task.send_time, task.repeat, now, task.interval_minutes)


def get_task_video(owner, task_id):
    with SessionLocal() as db:
        task = db.query(ScheduledTask).filter_by(owner_user_id=owner, id=task_id).first()
        if not task or task.video is None:
            raise LookupError("未找到定时任务视频")
        return video_path(owner, task.video), task.video["name"]


def _discard_video(owner, video):
    if video is not None:
        try:
            remove_video(owner, video)
        except (OSError, ValueError):
            # The DB may already have committed. Do not misreport a saved
            # schedule as failed or return a storage path to the client.
            logger.warning("定时任务视频清理失败，请核对存储 | owner_id=%s", owner)


def save_task(owner, values, task_id=None, *, now=None, video_upload=None):
    video = None
    if video_upload is not None:
        if values.get("remove_video"):
            raise ValueError("不能同时上传和移除视频")
        # Keep parsing and copying uploads outside the SQLite writer lock.
        # Check ownership again under the lock before publishing the new key.
        with SessionLocal() as db:
            preview = values if task_id is None else _merge_changes(_editable_task(db, owner, task_id), values)
            _validate(preview, has_video=True)
            _preview_destinations(db, owner, preview)
        video = store_video(owner, *video_upload)
    try:
        result, retired = _save_task(owner, values, task_id, now, video)
    except Exception:
        _discard_video(owner, video)
        raise
    _discard_video(owner, retired)
    return result


def _save_task(owner, values, task_id, now, video):
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        # Replay before checking current task state or bindings. The original
        # submission may already be sending, completed, edited or deleted.
        request_id = values.get("request_id")
        if request_id:
            fingerprint = digest(task_id, values)
            item = _receipt(db, owner, request_id, fingerprint)
            if item:
                return item, None
        task = _locked_task(db, owner, task_id, now)
        if task_id is not None:
            values = _merge_changes(task, values)
        retired = None
        if video is not None or values.get("remove_video"):
            retired, task.video = task.video, video
        _validate(values, has_video=task.video is not None)
        send_now = values.get("send_now", False)
        if send_now != bool(request_id):
            raise ValueError("立即发送需要独立的确认编号，请刷新后重试")
        if task.video is not None and values["enabled"]:
            video_path(owner, task.video)
        if task.status == "paused" and values["enabled"] and not send_now:
            raise TaskConflict("revision", "任务已暂停，请保存修改后从任务列表恢复。")
        config = values.get("clone")
        if config and not task.clone_config and config.get("bot_id") is not None:
            raise ValueError("新建任务使用各目标频道绑定的 Bot，请勿单独指定分发 Bot")
        selected, task.delivery_binding = _preview_destinations(db, owner, values)
        channel, _, target = selected[0]
        task.interval_minutes = values.get("interval_minutes")
        for key in ("my_channel_id", "content", "buttons", "repeat", "schedule_date", "send_time", "end_time"):
            setattr(task, key, values.get(key))
        start = _schedule(task, send_now, now or datetime.utcnow())
        task.content_is_html = bool(values.get("content_is_html") and not config)
        if config:
            targets = [row[2] for row in selected]
            previous = (task.clone_config or {}).get("settings", {})
            task.clone_config = clones.build_config(db, owner, config, targets, now, previous=previous)
            if send_now:
                task.clone_config["send_now"] = True
        else:
            task.clone_config = None
        task.target_channel = target
        task.status = "pending" if values["enabled"] else "paused"
        task.next_run_at = start if values["enabled"] else None
        db.add(task)
        db.flush()
        if request_id:
            db.add(ScheduledRequest(
                owner_user_id=owner, request_id=request_id, fingerprint=fingerprint,
                task_id=task.id, task_created_at=task.created_at,
            ))
        return _serialize(task, channel), retired


def set_enabled(owner, task_id, enabled, *, now=None, expected=None):
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        task = _locked_task(db, owner, task_id, now)
        if expected is not None:
            _assert_revision(task, expected)
        if task.status not in {"pending", "paused"}:
            raise TaskBusy("本次任务已结束，请编辑并重新安排发送时间")
        if enabled and task.status == "paused":
            if task.clone_config:
                selected, _ = validate_clone(db, task, now)
                channel = selected[0][0]
            else:
                channel, _, _ = resolve_target(db, owner, task.my_channel_id, task.target_channel)
                verify_delivery_binding(db, task)
            if task.video is not None:
                video_path(owner, task.video)
            task.next_run_at = _schedule(
                task, task.clone_config and task.clone_config.get("send_now"), now or datetime.utcnow(),
            )
            task.status = "pending"
        else:
            channel = db.query(MyChannel).filter_by(id=task.my_channel_id, owner_user_id=owner).first()
            if not enabled:
                task.status = "paused"
                task.next_run_at = None
        db.flush()
        return _serialize(task, channel)


def delete_task(owner, task_id):
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        task = _locked_task(db, owner, task_id)
        retired = task.video
        db.delete(task)
    _discard_video(owner, retired)
