"""Read one video for a clone form without creating a task or sending a message."""
import asyncio
from io import BytesIO
import shutil
from tempfile import TemporaryFile

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from auth.tenant import current_tenant_user_id
from bot.scheduled_clone import CloneError, read_post
from bot.media_timeouts import download_seconds
from bot.sender import DOWNLOAD_DIR, MAX_MEDIA_SIZE
from bot.local_api import MIB, RESERVE
from db.database import SessionLocal
from db.models import Account
from db.scheduled_clone_config import parse_source

router = APIRouter()
_slots = asyncio.Semaphore(2)
_VIDEO_TYPES = {"video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov"}


class SourceVideoRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    source_url: str = Field(min_length=1, max_length=512)
    account_id: PositiveInt | None = None


def _account_id(requested):
    owner = current_tenant_user_id()
    if not owner:
        raise HTTPException(401, "请先登录")
    with SessionLocal() as db:
        accounts = db.query(Account.id).filter_by(owner_user_id=owner, enabled=True)
        if requested is None:
            accounts = accounts.filter_by(is_default=True)
        else:
            accounts = accounts.filter_by(id=requested)
        row = accounts.first()
        if not row:
            raise HTTPException(400, "请选择当前用户已启用的采集账号")
        return row.id


class _VideoBuffer:
    """Telegram writes sequentially. Reject oversize data before writing it."""

    def __init__(self, file, size):
        self.file = file
        self.size = size

    def write(self, data):
        if self.file.tell() + len(data) > min(self.size, MAX_MEDIA_SIZE):
            raise HTTPException(413, "源视频超过标记大小或 2000 MB 上限")
        return self.file.write(data)

    def flush(self):
        self.file.flush()


class _VideoStream(StreamingResponse):
    def __init__(self, file, mime, headers):
        self.file = file
        async def blocks():
            while block := await asyncio.to_thread(file.read, MIB):
                yield block

        super().__init__(blocks(), media_type=mime, headers=headers)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.file.close()
            _slots.release()


async def _download(account_id, source, mid):
    post = await asyncio.wait_for(read_post(account_id, source, mid, ()), 30)
    # Prefer the linked item, then the first video in that same album.
    items = sorted(post, key=lambda m: m.id != mid) if isinstance(post, list) else [post]
    for item in items:
        document = getattr(item, "document", None)
        mime = getattr(document, "mime_type", "")
        if mime not in _VIDEO_TYPES:
            continue
        size = document.size
        if not size or not 0 < size <= MAX_MEDIA_SIZE:
            raise HTTPException(413, "源视频大小未知或超过 2000 MB，请选择本地参考文件")
        small = size <= 8 * MIB
        if not small and shutil.disk_usage(DOWNLOAD_DIR).free < size + RESERVE:
            raise HTTPException(507, "服务器可用空间不足，请稍后再试")
        file = BytesIO() if small else TemporaryFile(dir=DOWNLOAD_DIR)
        try:
            writer = _VideoBuffer(file, size)
            await asyncio.wait_for(item.download_media(file=writer), download_seconds(size))
            if file.tell() != size:
                raise HTTPException(502, "视频下载不完整，请重试")
            if small:
                data = file.getvalue()
                file.close()
                return data, mime
            return file, mime
        except BaseException:
            file.close()
            raise
    raise HTTPException(422, "这条帖子没有可用的 MP4、MOV 或 WebM 视频")


@router.post("/api/video-watermark/source")
async def download_source_video(payload: SourceVideoRequest, request: Request):
    try:
        source, mid = parse_source(payload.source_url)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    account_id = _account_id(payload.account_id)
    if _slots.locked():
        raise HTTPException(429, "正在下载其他视频，请稍后重试")
    await _slots.acquire()
    handed_off = False
    job = asyncio.create_task(_download(account_id, source, mid))
    try:
        while not (await asyncio.wait([job], timeout=2))[0]:
            if await request.is_disconnected():
                raise HTTPException(499, "已取消下载")
        data, mime = job.result()
        _account_id(account_id)
        headers = {
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="source-{mid}.{_VIDEO_TYPES[mime]}"',
        }
        if isinstance(data, bytes):
            return Response(data, media_type=mime, headers=headers)
        headers["Content-Length"] = str(data.tell())
        data.seek(0)
        stream = _VideoStream(data, mime, headers)
        handed_off = True
        return stream
    except HTTPException:
        raise
    except CloneError as exc:
        raise HTTPException(422, str(exc)) from None
    except asyncio.TimeoutError:
        raise HTTPException(504, "下载源视频超时，请稍后重试") from None
    except Exception:
        raise HTTPException(502, "无法读取源视频，请检查帖子链接和采集账号后重试") from None
    finally:
        if not handed_off:
            _slots.release()
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
            if not job.cancelled() and job.exception() is None:
                data, _ = job.result()
                if not isinstance(data, bytes):
                    data.close()
