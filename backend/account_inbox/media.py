"""Private Telegram message media storage with owner-safe paths."""

import mimetypes
import re
import uuid
from pathlib import Path


PRIVATE_MEDIA_ROOT = Path("data/account_private_media")
MAX_PRIVATE_MEDIA_BYTES = 50 * 1024 * 1024


class PrivateMediaError(ValueError):
    """Base error for private message media handling."""


def _safe_component(value, fallback="item"):
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "")).strip("._")
    return text or fallback


def safe_filename(filename, fallback="media"):
    raw = Path(str(filename or fallback)).name
    stem = _safe_component(Path(raw).stem, fallback)
    suffix = Path(raw).suffix.lower()
    return f"{stem}{suffix}"


def media_type_from_filename(filename, mime_type=""):
    mime = str(mime_type or "").lower()
    suffix = Path(filename or "").suffix.lower()
    if mime.startswith("image/") or suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}:
        return "photo"
    if mime.startswith("video/") or suffix in {".mp4", ".mov", ".mkv", ".webm", ".avi"}:
        return "video"
    if mime.startswith("audio/") or suffix in {".mp3", ".m4a", ".wav", ".flac", ".ogg"}:
        return "audio"
    if mime == "application/pdf" or suffix == ".pdf":
        return "document"
    return "document"


def media_extension(filename, mime_type=""):
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix:
        return suffix
    guessed = mimetypes.guess_extension(str(mime_type or "")) or ""
    return guessed.lower()


def media_directory(owner_user_id, account_id, telegram_user_id):
    values = (
        _safe_component(owner_user_id, "owner"),
        _safe_component(account_id, "account"),
        _safe_component(telegram_user_id, "peer"),
    )
    return PRIVATE_MEDIA_ROOT.joinpath(*values)


def make_media_path(owner_user_id, account_id, telegram_user_id, message_id, filename="", mime_type=""):
    directory = media_directory(owner_user_id, account_id, telegram_user_id)
    suffix = media_extension(filename, mime_type)
    path = directory / f"{_safe_component(message_id, 'message')}_{uuid.uuid4().hex}{suffix}"
    return path


def save_uploaded_media(content, filename, owner_user_id, account_id, telegram_user_id):
    payload = bytes(content or b"")
    if not payload:
        raise PrivateMediaError("媒体文件不能为空")
    if len(payload) > MAX_PRIVATE_MEDIA_BYTES:
        raise PrivateMediaError("媒体文件不能超过 50MB")
    path = make_media_path(
        owner_user_id,
        account_id,
        telegram_user_id,
        "outgoing",
        filename,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def resolve_media_path(value):
    text = str(value or "").strip()
    if not text:
        return None
    root = PRIVATE_MEDIA_ROOT.resolve()
    path = Path(text)
    if not path.is_absolute():
        path = Path(text)
    resolved = path.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise PrivateMediaError("媒体文件路径无效") from exc
    if resolved.is_symlink() or not resolved.is_file():
        raise PrivateMediaError("媒体文件不存在")
    return resolved


def media_info_from_message(message):
    media = getattr(message, "media", None)
    if not media:
        return {}
    file_info = getattr(message, "file", None)
    mime_type = str(getattr(file_info, "mime_type", "") or "")
    name = str(getattr(file_info, "name", "") or "")
    media_type = "document"
    if getattr(message, "photo", None):
        media_type = "photo"
    elif getattr(message, "video", None):
        media_type = "video"
    elif getattr(message, "voice", None):
        media_type = "voice"
    elif getattr(message, "audio", None):
        media_type = "audio"
    elif getattr(message, "gif", None):
        media_type = "animation"
    elif not name:
        media_type = media_type_from_filename(name, mime_type)
    return {
        "media_type": media_type,
        "media_name": name,
        "media_mime_type": mime_type,
        "media_size": getattr(file_info, "size", None),
        "media_width": getattr(file_info, "w", None),
        "media_height": getattr(file_info, "h", None),
        "media_duration": getattr(file_info, "duration", None),
    }
