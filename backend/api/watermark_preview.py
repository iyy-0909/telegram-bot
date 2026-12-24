"""Short-lived preview of downscaled frames. No original video upload or persistent files."""
import asyncio
import base64
import io
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from bot.watermark_config import WatermarkSettings, png_bytes
from bot.watermark_detection import detect_regions
from bot.watermark_video import VideoError, preview_clip, preview_frame

router = APIRouter()
_preview_slot = asyncio.Semaphore(1)


class PreviewRequest(BaseModel):
    settings: WatermarkSettings
    frames: list[str] = Field(min_length=1, max_length=16)
    reference_frames: list[str] | None = Field(default=None, min_length=9, max_length=9)
    neighbor_frame: str | None = None
    format: Literal["image", "mp4", "webm"] = "image"


def _jpeg(data):
    from PIL import Image

    prefix = "data:image/jpeg;base64,"
    if not data.startswith(prefix):
        raise ValueError("预览视频需要 JPEG 帧")
    raw = base64.b64decode(data[len(prefix):], validate=True)
    with Image.open(io.BytesIO(raw), formats=["JPEG"]) as image:
        if max(image.size) > 640:
            raise ValueError("预览帧尺寸异常")
    return raw


def _prepare(payload, diagnostics=None):
    import cv2
    import numpy as np

    settings = payload.settings
    frames = []
    references = payload.reference_frames or []
    neighbors = [payload.neighbor_frame] if payload.neighbor_frame is not None else []
    for data in payload.frames + references + neighbors:
        raw = png_bytes(data, 640) if payload.format == "image" and not references else _jpeg(data)
        image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if image is None or min(image.shape[:2]) < 32 or (frames and image.shape != frames[0].shape):
            raise ValueError("预览帧尺寸异常")
        frames.append(image)
    if settings.method in ("text", "fixed"):
        from bot.watermark_text import plan_text

        neighbor = frames.pop() if neighbors else None
        if references:
            frames, samples = frames[:len(payload.frames)], frames[len(payload.frames):]
        else:
            samples = [frames[i] for i in np.linspace(0, len(frames)-1, min(9, len(frames)), dtype=int)]
        marks, regions = plan_text(samples, settings)
        # Only consecutive frames can supply motion evidence. The nine
        # sampled frames are for locating and fitting the watermark only.
        if settings.method == "fixed":
            from bot.watermark_fixed import coverage, restore_frames
            frames = [frame for _, frame in restore_frames(enumerate(frames), marks, previous=neighbor)]
            if diagnostics is not None:
                diagnostics.append(coverage(marks))
            return frames, [r for m, r in zip(marks, regions) if m.hits]
        if neighbor is not None:
            for mark in marks:
                if mark.fixed_url:
                    mark.apply(neighbor, -.125)
                    mark.hits = 0
        timed = neighbor is not None or payload.format != "image"
        for index, frame in enumerate(frames):
            for mark in marks:
                mark.apply(frame, index / 8 if timed else None)
        regions = [region for mark, region in zip(marks, regions) if mark.hits]
    else:
        regions = settings.regions if settings.mode == "manual" else detect_regions(frames)
    return frames, regions


@router.post("/api/video-watermark/preview")
async def preview_video_watermark(payload: PreviewRequest):
    settings = payload.settings
    clip = payload.format != "image"
    fixed_still = not clip and settings.method == "fixed" and bool(payload.reference_frames) and len(payload.frames) == 1
    if not settings.enabled or ((clip or settings.mode == "auto") and not fixed_still and len(payload.frames) < 5):
        raise HTTPException(400, "请开启去水印，视频预览或自动识别需要至少 5 帧画面")
    if payload.neighbor_frame is not None and not payload.reference_frames:
        raise HTTPException(400, "相邻画面需要与辅助帧一起使用")
    text_still = settings.mode == "manual" and settings.target_text and len(payload.frames) == 1
    if payload.reference_frames and not (settings.method in ("text", "fixed") and (clip or text_still or fixed_still)):
        raise HTTPException(400, "辅助帧仅用于文字水印视频预览")
    if settings.method == "fixed" and not payload.reference_frames and len(payload.frames) < 5:
        raise HTTPException(400, "固定透明水印需要视频多帧样本")
    total = (sum(map(len, payload.frames)) + sum(map(len, payload.reference_frames or []))
             + len(payload.neighbor_frame or ""))
    if (not clip and len(payload.frames) > 9) or total > 940_000:
        raise HTTPException(413, "预览画面过大")
    async with _preview_slot:
        try:
            diagnostics = []
            frames, regions = await asyncio.to_thread(_prepare, payload, diagnostics)
            if not regions:
                reason = "未识别到固定水印"
                if settings.method in ("text", "fixed"):
                    reason = "未匹配指定文字" if settings.target_text else "未识别到文字水印"
                return {"regions": [], "image": "", "video": "",
                        "message": f"{reason}，未处理画面。可更换片段或调整选区。"}
            if clip:
                result = await preview_clip(frames, settings, regions, payload.format)
            elif settings.method in ("text", "fixed"):
                import cv2
                result = cv2.imencode(".png", frames[0])[1].tobytes()
            else:
                result = await preview_frame(frames[0], settings, regions)
            encoded = base64.b64encode(result).decode()
            return {
                "regions": [r.model_dump() for r in regions],
                "image": "" if clip else "data:image/png;base64," + encoded,
                "video": f"data:video/{payload.format};base64," + encoded if clip else "",
                "message": f"已处理 {len(regions)} 处水印" + ("，" + diagnostics[0] if diagnostics else ""),
            }
        except VideoError as exc:
            raise HTTPException(422, str(exc)) from None
        except Exception:
            raise HTTPException(400, "预览失败，请检查图片或更换参考视频") from None
