import json
import hashlib
import re
import os
import tempfile
from pathlib import Path

from telethon.extensions import html

from account_inbox.media import MAX_PRIVATE_MEDIA_BYTES, media_directory
from db.crud_settings import get_setting, set_setting


MAX_PHRASE_MEDIA = 10


def get_preferences(account):
    value = get_setting(f"inbox_reply:{account.id}", "{}", account.owner_user_id)
    settings = json.loads(value)
    return {
        "phrases": settings.get("phrases", []),
        "prompt": settings.get("prompt", ""),
    }


def phrase_file(account, ref):
    if not re.fullmatch(r"[0-9a-f]{64}", ref):
        raise ValueError("常用语附件编号无效")
    path = media_directory(account.owner_user_id, account.id, "phrases") / ref
    if path.is_symlink() or not path.is_file():
        raise ValueError("当前账号的常用语附件不存在，请重新上传")
    if not 0 < path.stat().st_size <= MAX_PRIVATE_MEDIA_BYTES:
        raise ValueError("请选择非空且不超过 50MB 的附件")
    return path


def phrase_files(account, media):
    attachments = media if isinstance(media, list) else [media]
    if not 1 <= len(attachments) <= MAX_PHRASE_MEDIA:
        raise ValueError(f"每条常用语可添加 1 至 {MAX_PHRASE_MEDIA} 个附件")
    return [phrase_file(account, item["ref"]) for item in attachments]


def media_caption(text, rich):
    try:
        body, entities = html.parse(text) if rich else (text, None)
    except (ValueError, TypeError, IndexError, AssertionError) as exc:
        raise ValueError("媒体说明的 HTML 格式不正确") from exc
    if len(body.encode("utf-16-le")) // 2 > 1024:
        raise ValueError("媒体说明不能超过 1024 个字符，请缩短后发送")
    return body, entities


def store_phrase_file(account, content, filename, mime):
    if not content or len(content) > MAX_PRIVATE_MEDIA_BYTES:
        raise ValueError("请选择非空且不超过 50MB 的附件")
    ref = hashlib.sha256(content).hexdigest()
    path = media_directory(account.owner_user_id, account.id, "phrases") / ref
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            staging = Path(temp.name)
        try:
            staging.write_bytes(content)
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)
    name = re.sub(r"[:\x00-\x1f]", "_", Path((filename or "附件").replace("\\", "/")).name)[:180]
    mime = (mime or "").partition(";")[0].strip()
    return {"ref": ref, "name": name or "附件",
            "mime": mime if re.fullmatch(r"[\w.+-]+/[\w.+-]+", mime) and len(mime) <= 160 else "application/octet-stream"}


def save_preferences(account, phrases, prompt=None):
    items = []
    for item in phrases:
        if isinstance(item, str):
            if item.strip():
                items.append(item.strip())
            continue
        media = item.get("media")
        rich = item["format"] == "html"
        if media is not None:
            phrase_files(account, media)
            media_caption(item["text"], rich)
        elif rich and item["text"].strip() and not html.parse(item["text"])[0].strip():
            raise ValueError("请为常用语添加可见文字或附件")
        if item["text"].strip() or media:
            items.append(item)
    settings = {"phrases": items, "prompt": get_preferences(account)["prompt"] if prompt is None else prompt.strip()}
    set_setting(f"inbox_reply:{account.id}", json.dumps(settings, ensure_ascii=False),
                owner_user_id=account.owner_user_id)
    return settings
