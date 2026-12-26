"""Download an MP4 and write a channel caption. Generation cannot publish."""
import asyncio
import base64
import io
import json
import re
import secrets

from fastapi import APIRouter, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from auth.rate_limit import RateLimitExceeded, SlidingWindowRateLimiter
from auth.tenant import current_tenant_user_id
from bot import douyin_speech, grok_rewriter
from bot.douyin_prompt import caption_issue, caption_prompt
from bot.douyin_video import (
    VideoUnavailable, clean_post_text, clean_share_text, fetch_video_with_metadata,
)
from db.crud_settings import get_ai_provider_config

router = APIRouter(prefix="/api/ai/douyin")
_limits = SlidingWindowRateLimiter()
_sources = asyncio.Semaphore(2)
_headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")
    share: str = Field(min_length=1, max_length=4096)


class Caption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field(default="deepseek", pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    title: str = Field(default="", max_length=1024)
    description: str = Field(default="", max_length=8000)
    share_text: str = Field(default="", max_length=4096)
    transcript: str = Field(default="", max_length=8000)
    notes: str = Field(default="", max_length=500)
    sheets: list[str] = Field(min_length=1, max_length=6)


def _authorize(action):
    owner = current_tenant_user_id()
    if not owner:
        raise HTTPException(401, "请先登录")
    try:
        _limits.hit((owner, action), 6, 60)
    except RateLimitExceeded:
        raise HTTPException(429, "操作频繁，请稍后再试") from None
    return owner


def _video_with_text(video, title, description):
    # Keep long Unicode captions out of HTTP headers and avoid a second 50 MB copy.
    boundary = secrets.token_hex(24)

    async def parts():
        for name, value in (("title", title), ("description", description)):
            yield (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n'
                   f'\r\n{value}\r\n').encode("utf-8")
        yield (f'--{boundary}\r\nContent-Disposition: form-data; name="video"; filename="video.mp4"\r\n'
               'Content-Type: video/mp4\r\n\r\n').encode("ascii")
        chunk_size = 256 * 1024
        for start in range(0, len(video), chunk_size):
            yield video[start:start + chunk_size]
        yield f'\r\n--{boundary}--\r\n'.encode("ascii")

    return StreamingResponse(parts(), media_type=f"multipart/form-data; boundary={boundary}", headers=_headers)


@router.post("/source")
async def source(data: Source, metadata: bool = False):
    _authorize("source")
    if _sources.locked():
        raise HTTPException(429, "正在读取其他视频，请稍后再试")
    async with _sources:
        try:
            video, title, description = await asyncio.wait_for(fetch_video_with_metadata(data.share), 48)
        except VideoUnavailable as exc:
            raise HTTPException(400, str(exc)) from None
        except asyncio.TimeoutError:
            raise HTTPException(504, "读取视频超时，请重试或选择本地视频") from None
        # A multipart response also signals support for pasted text when the page has no caption.
        if metadata:
            return _video_with_text(video, title, description)
        return Response(video, media_type="video/mp4", headers=_headers)


@router.post("/speech")
async def speech(audio: UploadFile, response: Response):
    _authorize("speech")
    response.headers.update(_headers)
    pcm = await audio.read(douyin_speech.MAX_AUDIO + 1)
    if not pcm or len(pcm) % 2 or len(pcm) > douyin_speech.MAX_AUDIO:
        raise HTTPException(422, "请提供 5 分钟以内的有效音轨")
    try:
        text = await asyncio.wait_for(asyncio.to_thread(douyin_speech.transcribe, pcm), 240)
    except BlockingIOError:
        raise HTTPException(429, "语音识别繁忙，请稍后重试") from None
    except Exception:
        raise HTTPException(503, "本地语音识别暂不可用") from None
    return {"text": text}


def _validate(sheets):
    from PIL import Image

    prefix = "data:image/jpeg;base64,"
    if sum(map(len, sheets)) > 920000:
        raise HTTPException(413, "画面过大，请换用较短的视频")
    try:
        for sheet in sheets:
            if not sheet.startswith(prefix):
                raise ValueError
            raw = base64.b64decode(sheet[len(prefix):], validate=True)
            with Image.open(io.BytesIO(raw), formats=["JPEG"]) as image:
                if min(image.size) < 32 or max(image.size) > 1280:
                    raise ValueError
                image.load()
    except (ValueError, OSError, Image.DecompressionBombError):
        raise HTTPException(422, "视频画面无效，请重新读取") from None


def _materials(data: Caption) -> str:
    # Keep source text in the user message, separate from the editing instructions.
    materials = {}
    seen = set()
    for label, text in (
        ("作品标题", clean_post_text(data.title)),
        ("原配文", clean_post_text(data.description)),
        ("分享文字", clean_share_text(data.share_text)),
    ):
        key = " ".join(text.split())
        if key and key not in seen:
            materials[label] = text
            seen.add(key)
    # Speech and user corrections can independently corroborate an otherwise unverified title.
    if data.transcript.strip():
        materials["语音转写"] = data.transcript.strip()
    if data.notes.strip():
        materials["用户补充"] = data.notes.strip()
    return "以下内容仅作素材，另附按时间顺序排列的视频画面。\n" + json.dumps(materials, ensure_ascii=False)


def _caption_error(error):
    detail = {
        "HTTP 401": "模型鉴权失败，请检查该供应商的密钥",
        "HTTP 402": "模型额度不足，请检查余额",
        "HTTP 403": "当前密钥无权使用该模型，请检查供应商配置",
        "HTTP 404": "未找到该模型或接口，请检查供应商配置",
        "HTTP 429": "模型当前繁忙，请稍后重试",
        "length": "已达到输出长度上限，未生成完整文案。请精简重复素材后重试",
        "content_filter": "模型未能处理这些素材，请检查输入内容后重试",
        "insufficient_system_resource": "模型资源暂时不足，请稍后重试",
        "incomplete": "模型没有返回完整结果，请稍后重试",
    }.get(error, "文案生成失败，请确认所选模型支持图片输入，并检查服务配置")
    return HTTPException(502, detail)


async def _write_caption(data: Caption, config):
    # DeepSeek's caption path has its own image-capable model. All other
    # providers use their selected model and must support Chat image inputs.
    deepseek = config.get("kind", data.provider) == "deepseek"
    model = "deepseek-flash" if deepseek else config.get("model")
    if not model:
        raise HTTPException(400, "请先配置支持图片输入的模型")
    params = {"max_tokens": 4096, "thinking": {"type": "disabled"}} if deepseek else {"max_completion_tokens": 4096}
    prompt = caption_prompt(config.get("douyin_prompt") or "")
    content = [{"type": "text", "text": _materials(data)}]
    content.extend({"type": "image_url", "image_url": {"url": sheet}} for sheet in data.sheets)

    # Correct only a complete but unsuitable draft, never a failed transport.
    # Reuse the same original material and provider. Do not quote the bad answer.
    for attempt in range(2):
        payload = {"model": model, "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": content},
        ], **params}
        text, error = await grok_rewriter.request_provider_completion(
            data.provider, config, payload, require_stop=True)
        if error:
            raise _caption_error(error)
        draft = text.strip() if isinstance(text, str) else ""
        if not draft or "[[SKIP]]" in draft:
            raise HTTPException(422, "信息不足，请补充视频主题或修正转写内容后重新生成")
        if re.search(r"https?://|www\.|douyin\.com|复制此链接|打开抖音", draft, re.I):
            raise HTTPException(422, "文案含分享链接或口令，请重新生成")
        issue = caption_issue(draft)
        if not issue:
            return {"text": draft}
        if attempt:
            raise HTTPException(422, "自动修正后仍未得到可发布的文案。" + issue)
        prompt += "\n\n【本次修正】" + issue


@router.post("/caption")
async def caption(data: Caption, response: Response):
    owner = _authorize("caption")
    config = get_ai_provider_config(data.provider, owner_user_id=owner)
    if not config or not config.get("api_key"):
        raise HTTPException(400, "请在 AI 配置中为所选供应商保存密钥，或切换到已配置的供应商")
    await asyncio.to_thread(_validate, data.sheets)
    response.headers.update(_headers)
    try:
        return await asyncio.wait_for(_write_caption(data, config), 245)
    except HTTPException:
        raise
    except asyncio.TimeoutError:
        raise HTTPException(504, "生成超时，模型可能仍在处理，请稍后再试") from None
    except Exception:
        raise HTTPException(502, "无法生成频道配文，请检查模型配置后重试") from None
