"""Customer-owned scheduled posts. Persist UTC instants independently of the host timezone."""
from datetime import datetime, timedelta
import re
from urllib.parse import urlsplit

from sqlalchemy import and_

from bot.entity_formatter import utf16_len
from db import scheduled_clone_config as clones
from db.crud_bot import normalize_target_channel
from db.crud_users import lock_access_changes
from db.database import SessionLocal
from db.models import BotAccount, MyChannel, ScheduledTask


BEIJING = timedelta(hours=8)
DAY = timedelta(days=1)
DEFAULT_WINDOW = timedelta(minutes=10)


class TaskBusy(ValueError):
    pass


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


def _validate(values):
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
    elif not values["content"].strip() or utf16_len(values["content"]) > 4096:
        raise ValueError("请输入 1 至 4096 个字符的消息内容")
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


def _usable(channel, bot):
    if not channel or channel.status != "enabled" or not (channel.chat_id or channel.username):
        return False
    if channel.last_check_at and (
        not channel.bot_is_member or (channel.channel_type == "channel" and not channel.can_post_messages)
    ):
        return False
    return bool(bot and bot.enabled and (bot.token or "").strip())


def resolve_target(db, owner, channel_id, expected=None):
    channel, bot = _channels(db, owner).filter(MyChannel.id == channel_id).first() or (None, None)
    if not _usable(channel, bot):
        raise ValueError("请在「我的频道」启用目标频道，并绑定可发帖的分发 Bot")
    # Prefer stable numeric IDs. Do not silently redirect an alarm after a channel edit.
    target = normalize_target_channel(channel.chat_id or channel.username)
    if expected and expected != target:
        raise ValueError("目标频道标识已改变，请编辑任务并重新确认频道")
    return channel, bot, target


def _serialize(task, channel):
    return {
        "id": task.id, "my_channel_id": task.my_channel_id,
        "channel_title": (channel.title if channel else "") or task.target_channel,
        "clone": task.clone_config["settings"] if task.clone_config else None,
        "send_now": bool(task.clone_config and task.clone_config.get("send_now")),
        "content": task.content, "buttons": task.buttons,
        "content_is_html": bool(task.content_is_html),
        "schedule_date": task.schedule_date, "repeat": task.repeat, "interval_minutes": task.interval_minutes,
        "send_time": task.send_time, "end_time": task.end_time,
        "enabled": task.status in {"pending", "sending"}, "status": task.status,
        "next_run_at": _local_text(task.next_run_at), "last_run_at": _local_text(task.last_run_at),
        "last_status": task.last_status, "last_error": task.last_error,
        "last_message_id": task.last_message_id,
        "last_media_result": (task.clone_config or {}).get("last_media_result", ""),
    }


def clone_options(owner):
    with SessionLocal() as db:
        return clones.get_options(db, owner)


def validate_clone(db, task, now=None):
    config = task.clone_config["settings"]
    clones.validate_resources(db, task.owner_user_id, config, now)
    ids = [task.my_channel_id, *config["additional_channel_ids"]]
    for channel_id, target in zip(ids, task.clone_config["targets"], strict=True):
        resolve_target(db, task.owner_user_id, channel_id, target)


def list_tasks(owner):
    with SessionLocal() as db:
        channels = {}
        options = []
        for channel, bot in _channels(db, owner).order_by(MyChannel.id.desc()):
            channels[channel.id] = channel
            if _usable(channel, bot):
                options.append({
                    "id": channel.id, "title": channel.title, "username": channel.username,
                    "chat_id": channel.chat_id, "group_name": channel.group_name,
                    "status": channel.status, "bot_id": bot.id, "bot_name": bot.name,
                })
        tasks = db.query(ScheduledTask).filter_by(owner_user_id=owner).order_by(ScheduledTask.id.desc())
        return {"items": [_serialize(t, channels.get(t.my_channel_id)) for t in tasks], "channels": options}


def _editable_task(db, owner, task_id):
    task = db.query(ScheduledTask).filter_by(id=task_id, owner_user_id=owner).with_for_update().first()
    if not task:
        raise LookupError("未找到定时任务")
    if task.status == "sending":
        raise TaskBusy("任务正在发送，请稍后刷新再操作")
    return task


def _schedule(task, send_now, now):
    if send_now:
        # Use the same atomic claim and receipt flow as a timed one-off clone.
        local = now + BEIJING
        task.schedule_date = local.strftime("%Y-%m-%d")
        task.send_time = local.strftime("%H:%M")
        return now
    return next_run(task.schedule_date, task.send_time, task.repeat, now, task.interval_minutes)


def save_task(owner, values, task_id=None, *, now=None):
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        task = _editable_task(db, owner, task_id) if task_id is not None else ScheduledTask(owner_user_id=owner)
        _validate(values)
        channel, _, target = resolve_target(db, owner, values["my_channel_id"])
        task.interval_minutes = values.get("interval_minutes")
        for key in ("my_channel_id", "content", "buttons", "repeat", "schedule_date", "send_time", "end_time"):
            setattr(task, key, values.get(key))
        send_now = values.get("send_now", False)
        start = _schedule(task, send_now, now or datetime.utcnow())
        config = values.get("clone")
        task.content_is_html = bool(values.get("content_is_html") and not config)
        if config:
            if not task.clone_config and config.get("bot_id") is not None:
                raise ValueError("新建任务使用各目标频道绑定的 Bot，请勿单独指定分发 Bot")
            targets = [target] + [resolve_target(db, owner, item)[2] for item in config["additional_channel_ids"]]
            task.clone_config = clones.build_config(db, owner, config, targets, now)
            if send_now:
                task.clone_config["send_now"] = True
        else:
            task.clone_config = None
        task.target_channel = target
        task.status = "pending" if values["enabled"] else "paused"
        task.next_run_at = start if values["enabled"] else None
        db.add(task)
        db.flush()
        return _serialize(task, channel)


def set_enabled(owner, task_id, enabled, *, now=None):
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        task = _editable_task(db, owner, task_id)
        if task.status not in {"pending", "paused"}:
            raise TaskBusy("本次任务已结束，请编辑并重新安排发送时间")
        if enabled and task.status == "paused":
            channel, _, _ = resolve_target(db, owner, task.my_channel_id, task.target_channel)
            if task.clone_config:
                validate_clone(db, task, now)
            task.next_run_at = _schedule(
                task, task.clone_config and task.clone_config.get("send_now"), now or datetime.utcnow(),
            )
            task.status = "pending"
        else:
            channel = db.query(MyChannel).filter_by(id=task.my_channel_id, owner_user_id=owner).first()
            if not enabled:
                task.status = "paused"
                task.next_run_at = None
        return _serialize(task, channel)


def delete_task(owner, task_id):
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        db.delete(_editable_task(db, owner, task_id))
