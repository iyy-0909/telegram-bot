import re
from datetime import datetime


DEFAULT_TITLE = "{account}"
DEFAULT_BODY = "消息:\n{text}\n\n聊天名称:\n{chat_title}\n\n用户名:\n{username}\n\n时间:\n{time}"
VARIABLES = {"account", "account_name", "chat_title", "sender", "username", "text", "time", "source"}
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
SOURCES = {"private": "私聊", "group": "群组", "channel": "频道"}


def validate_template(value: str, *, title=False) -> str:
    label, limit = ("通知标题", 100) if title else ("通知正文", 1000)
    if value == "":
        return ""  # Explicit reset. Omitted fields are handled by the settings store.
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    if not value.strip():
        raise ValueError(f"{label}不能全为空白")
    if title and value.splitlines() != [value]:
        raise ValueError("通知标题只能填写一行")
    if len(value) > limit:
        raise ValueError(f"{label}最多 {limit} 个字符")
    rest = PLACEHOLDER.sub("", value)
    if "{" in rest or "}" in rest or any(key not in VARIABLES for key in PLACEHOLDER.findall(value)):
        raise ValueError(f"{label}有未知变量或不完整的花括号")
    return value.strip()


def _render(template, values):
    # Substitute once: braces in Telegram content are always literal text.
    return PLACEHOLDER.sub(lambda match: values[match[1]], template)


def render_notification(setting, *, account, chat_title, sender, username, text, sent_at, source):
    values = {
        "account": account, "account_name": setting.get("account_name") or account,
        "chat_title": chat_title, "sender": sender, "username": username,
        "text": text, "time": sent_at.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
        "source": SOURCES.get(source, "其他"),
    }
    title = _render(setting.get("title_template") or DEFAULT_TITLE, values)
    title = " ".join(title.splitlines()).strip() or "-"
    if len(title) > 100:
        title = title[:99] + "…"
    body = _render(setting.get("body_template") or DEFAULT_BODY, values)
    if setting.get("body_template") and len(body.encode("utf-8")) > 4000:
        body = body.encode("utf-8")[:3997].decode("utf-8", errors="ignore") + "…"
    return title, body


def _media_label(message) -> str:
    if getattr(message, "photo", None):
        return "[图片]"
    if getattr(message, "video", None) or getattr(message, "video_note", None):
        return "[视频]"
    if getattr(message, "voice", None):
        return "[语音]"
    if getattr(message, "audio", None):
        return "[音频]"
    if getattr(message, "sticker", None):
        return "[贴纸]"
    if getattr(message, "gif", None):
        return "[动图]"
    if getattr(message, "contact", None):
        return "[联系人]"
    if getattr(message, "geo", None):
        return "[位置]"
    if getattr(message, "poll", None):
        return "[投票]"
    if getattr(message, "document", None):
        file_name = getattr(getattr(message, "file", None), "name", None)
        return f"[文件] {file_name}" if file_name else "[文件]"
    if getattr(message, "action", None):
        return "[服务消息]"
    return ""


def message_summary(message) -> str:
    text = (getattr(message, "message", None) or "").strip()
    media = _media_label(message)
    if media and text:
        return f"{media}\n{text}"
    return media or text or "[不支持预览的消息]"


def entity_display_name(entity, fallback: str = "-") -> str:
    title = (getattr(entity, "title", None) or "").strip()
    if title:
        return title

    full_name = " ".join(
        part.strip()
        for part in (
            getattr(entity, "first_name", None) or "",
            getattr(entity, "last_name", None) or "",
        )
        if part and part.strip()
    )
    return full_name or fallback


def entity_username(entity) -> str:
    username = (getattr(entity, "username", None) or "").strip().lstrip("@")
    return f"@{username}" if username else "-"


def notification_priority(event) -> str:
    message = getattr(event, "message", None)
    if getattr(event, "is_private", False) or getattr(message, "mentioned", False):
        return "high"
    return "default"


def format_notification_body(chat_title: str, username: str, text: str, sent_at: datetime) -> str:
    return render_notification(
        {}, account="-", chat_title=chat_title, sender="-", username=username,
        text=text, sent_at=sent_at, source="unknown",
    )[1]
