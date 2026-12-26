"""Private MP4 attachments. The database stores a generated key, never a client path."""
import os
import re
import secrets
import unicodedata
from pathlib import Path
from typing import BinaryIO

from bot.local_api import CLOUD_LIMIT

ROOT = Path("data/scheduled-videos")
MISSING = "视频附件缺失或损坏，请重新上传"
INVALID = "请上传包含可播放视频画面的 MP4 文件"


def _file(owner: int, key: str) -> Path:
    if type(owner) is not int or owner <= 0 or not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError(MISSING)
    folder = ROOT / str(owner)
    path = folder / f"{key}.mp4"
    if ROOT.is_symlink() or folder.is_symlink() or path.is_symlink():
        raise ValueError(MISSING)
    return path


def _check_mp4(path: Path):
    # Constrain the demuxer to local MP4 data. Never open nested media URLs.
    try:
        import av
    except ImportError:
        raise ValueError("视频校验组件不可用，请联系管理员") from None
    with path.open("rb") as file:
        header = file.read(12)
        if header[4:8] != b"ftyp" or header[8:12] in (b"qt  ", b"avif", b"heic", b"mif1"):
            raise ValueError(INVALID)
        file.seek(0)
        try:
            with av.open(file, format="mov", options={"protocol_whitelist": "file",
                                                     "enable_drefs": "0", "use_absolute_path": "0"}) as media:
                video = next(s for s in media.streams.video if not s.disposition & av.stream.Disposition.attached_pic)
                video.thread_count = 1
                if not 0 < video.width * video.height <= 8192 * 4320:
                    raise ValueError(INVALID)
                next(media.decode(video))
        except (StopIteration, av.error.FFmpegError, ValueError, OverflowError, OSError):
            raise ValueError(INVALID) from None


def store_video(owner: int, stream: BinaryIO, filename: str) -> dict:
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name.lower().endswith(".mp4") or not name[:-4].strip():
        raise ValueError(INVALID)
    stem = "".join(c for c in name[:-4] if not unicodedata.category(c).startswith("C"))
    key = secrets.token_hex(16)
    path = _file(owner, key)
    created = False
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("xb") as dest:
            created = True
            os.fchmod(dest.fileno(), 0o600)
            size = 0
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                if size > CLOUD_LIMIT:
                    raise ValueError("视频文件不能超过 50 MB")
                dest.write(chunk)
            dest.flush()
            os.fsync(dest.fileno())
        _check_mp4(path)
        return {"key": key, "size": size, "name": (stem[:96].strip() or "video") + ".mp4"}
    except Exception as exc:
        if created:
            path.unlink(missing_ok=True)
        if isinstance(exc, OSError):
            raise ValueError("视频保存失败，请检查存储空间或重新上传") from None
        raise


def video_path(owner: int, meta: dict) -> Path:
    if not isinstance(meta, dict) or type(meta.get("size")) is not int or not 0 < meta["size"] <= CLOUD_LIMIT:
        raise ValueError(MISSING)
    path = _file(owner, meta.get("key"))
    try:
        if path.is_file() and path.stat().st_size == meta["size"]:
            return path
    except OSError:
        pass
    raise ValueError(MISSING)


def remove_video(owner: int, meta: dict) -> None:
    _file(owner, meta.get("key")).unlink(missing_ok=True)
