"""One explicit publication per confirmation. Never retry an ambiguous Bot API call."""
from datetime import datetime, timedelta
import hashlib
import json
from tempfile import SpooledTemporaryFile
from typing import Literal

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import IntegrityError

from auth.runtime_access import get_owner_runtime_access
from auth.tenant import current_tenant_user_id
from bot import bot_sender
from bot.douyin_video import MAX_VIDEO
from bot.entity_formatter import utf16_len
from db.crud_scheduled_tasks import _channels, _usable, resolve_target
from db.crud_users import lock_access_changes
from db.database import SessionLocal
from db.models import DouyinDelivery, MyChannel

router = APIRouter(prefix="/api/ai/douyin")


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class Publication(Receipt):
    channel_id: int = Field(gt=0)
    binding: str = Field(pattern=r"^[a-f0-9]{64}$")
    mode: Literal["text", "video"]
    text: str = Field(min_length=1, max_length=4096)
    confirmed: Literal[True]


def _owner(db):
    owner = current_tenant_user_id()
    if not owner:
        raise HTTPException(401, "请先登录")
    for feature in ("ai_settings", "scheduled_tasks"):
        if not get_owner_runtime_access(owner, feature, db=db).allowed:
            raise HTTPException(403, "发送需要 AI 配置和定时任务权限，仍可复制文案")
    return owner


def _option(channel, bot):
    info = {
        "id": channel.id, "title": channel.title, "username": channel.username,
        "chat_id": channel.chat_id, "group_name": channel.group_name, "status": channel.status,
        "bot_id": bot.id, "bot_name": bot.name, "bot_username": bot.username,
    }
    # A bot or channel edit invalidates previews opened before the change.
    revision = json.dumps([info, str(bot.updated_at)], sort_keys=True).encode()
    info["binding"] = hashlib.sha256(revision).hexdigest()
    return info


@router.get("/channels")
def channels():
    with SessionLocal() as db:
        owner = _owner(db)
        return {"channels": [
            _option(c, b) for c, b in _channels(db, owner).order_by(MyChannel.id.desc())
            if c.channel_type in ("", "channel") and _usable(c, b)
        ]}


def _result(row):
    status = row.status
    if status == "sending" and row.created_at < datetime.utcnow() - timedelta(minutes=6):
        status = "unknown"
    return {"status": status, "message_id": row.message_id}


@router.post("/receipt")
def receipt(data: Receipt):
    with SessionLocal() as db:
        owner = _owner(db)
        row = db.query(DouyinDelivery).filter_by(owner_user_id=owner, request_id=data.request_id).first()
        return _result(row) if row else {"status": "unknown"}


def _check_video(upload):
    import av

    if not upload.size or upload.size > MAX_VIDEO:
        raise HTTPException(413, "请选择 50 MB 以内的 MP4 视频")
    file = upload.file
    try:
        if file.read(12)[4:8] != b"ftyp":
            raise ValueError
        # PyAV cannot reliably seek Starlette's in-memory spooled stream.
        # Rollover uses the request's own temporary file, closed by FastAPI.
        if isinstance(file, SpooledTemporaryFile):
            file.rollover()
        file.seek(0)
        with av.open(file, format="mov", options={"enable_drefs": "0"}) as container:
            if not container.streams.video:
                raise ValueError
    except (ValueError, OSError, av.error.FFmpegError):
        raise HTTPException(400, "视频无法读取，请改用 MP4 或仅发送文案") from None
    file.seek(0)
    digest = hashlib.file_digest(file, "sha256").digest()
    file.seek(0)
    return digest


def _claim(data, fingerprint):
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        owner = _owner(db)
        row = db.query(DouyinDelivery).filter_by(owner_user_id=owner, request_id=data.request_id).first()
        if row:
            if row.fingerprint != fingerprint:
                raise HTTPException(409, "本次确认已用于其他内容，请核对原发送结果")
            return _result(row)
        try:
            channel, bot, target = resolve_target(db, owner, data.channel_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if channel.channel_type not in ("", "channel") or _option(channel, bot)["binding"] != data.binding:
            raise HTTPException(409, "频道或机器人已变更，请刷新后重新确认")
        db.add(DouyinDelivery(owner_user_id=owner, request_id=data.request_id,
                              fingerprint=fingerprint, status="sending"))
        return owner, bot.token, target


@router.post("/publish")
def publish(payload: str = Form(...), video: UploadFile | None = None):
    try:
        data = Publication.model_validate_json(payload)
    except ValidationError:
        raise HTTPException(422, "发送信息不完整，请重新预览并确认") from None
    limit = 1024 if data.mode == "video" else 4096
    if not data.text.strip() or utf16_len(data.text) > limit:
        raise HTTPException(422, f"文案长度须为 1 至 {limit} 个字符")
    if (video is not None) != (data.mode == "video"):
        raise HTTPException(422, "附件与所选发送方式不一致")
    digest = _check_video(video) if video else b""
    fingerprint = hashlib.sha256(data.model_dump_json().encode() + digest).hexdigest()
    try:
        claim = _claim(data, fingerprint)
    except IntegrityError:
        raise HTTPException(409, "正在处理本次确认，请查询发送结果") from None
    if isinstance(claim, dict):
        return claim
    owner, token, target = claim
    status, message_id = "unknown", None
    try:
        if video:
            result = bot_sender.request_post(token, "sendVideo", {
                "chat_id": target, "caption": data.text, "supports_streaming": True,
            }, {"video": video.file})
        else:
            result = bot_sender.request_post(token, "sendMessage", {
                "chat_id": target, "text": data.text, "disable_web_page_preview": True,
            })
        mid = result["result"]["message_id"]
        if type(mid) is int and mid > 0:
            status, message_id = "sent", mid
    except bot_sender.BotApiError as exc:
        if exc.error_code and 400 <= exc.error_code < 500:
            status = "rejected"
    except Exception:
        # The remote service might have accepted the request before the connection broke.
        pass
    with SessionLocal.begin() as db:
        db.query(DouyinDelivery).filter_by(owner_user_id=owner, request_id=data.request_id).update(
            {"status": status, "message_id": message_id})
    return {"status": status, "message_id": message_id}
