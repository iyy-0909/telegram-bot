"""Account greetings. Old accounts still have only greeting_message."""

from telethon.extensions import html

from account_inbox.preferences import phrase_file


def account_greetings(account):
    messages = getattr(account, "greeting_messages", None)
    if messages is not None:
        return messages
    text = (getattr(account, "greeting_message", "") or "").strip()
    return [{"text": text, "media": None}] if text else []


def validate_greetings(messages, account=None):
    for index, item in enumerate(messages, start=1):
        label = f"第 {index} 条问候消息"
        media = item.get("media")
        if media:
            if account is None:
                raise ValueError("请先添加账号，再上传问候附件")
            try:
                phrase_file(account, media["ref"])
            except ValueError as exc:
                raise ValueError(f"{label}的附件不存在，请重新上传") from exc
        text = item.get("text", "").strip()
        try:
            body = html.parse(text)[0]
        except (ValueError, TypeError, IndexError, AssertionError) as exc:
            raise ValueError(f"{label}的 HTML 格式不正确") from exc
        if not media and not body.strip():
            raise ValueError(f"{label}请填写文字或上传附件")
        limit = 1024 if media else 4096
        if len(body.encode("utf-16-le")) // 2 > limit:
            raise ValueError(f"{label}不能超过 {limit} 个字符")
