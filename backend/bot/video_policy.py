"""Prepare a video once per download, owner and configuration, outside SendQueue."""
import asyncio
import json
import time
from pathlib import Path
from uuid import uuid4

from bot.bot_sender import guess_media_type
from bot.runtime_queue import runtime_queue_state
from bot.sender import safe_remove
from bot.watermark_config import WatermarkSettings
from bot.watermark_video import VideoError, transform
from db.models import ListenerTask


_worker = asyncio.Semaphore(1)


def _config(task):
    value = getattr(task, "video_watermark", None)
    if isinstance(value, WatermarkSettings):
        return value.model_dump()
    return value or {}


def video_enabled(task):
    return bool(_config(task).get("enabled"))


def _videos(prepared, task):
    if not video_enabled(task):
        return []
    files = prepared.get("_media_original_files", prepared.get("files")) or []
    return [str(p) for p in files if guess_media_type(str(p)) == "video"]


def _key(task):
    return json.dumps([getattr(task, "owner_user_id", None), _config(task)], sort_keys=True)


def video_pending(prepared, task):
    return bool(_videos(prepared, task)) and _key(task) not in prepared.get("_watermark_results", {})


async def _process(path, task, prepared, settings):
    directory = Path(prepared.get("temp_dir") or Path(path).parent)
    output = directory / f"processed-{uuid4().hex}.mp4"
    start = time.monotonic()
    task_id = getattr(task, "id", None)
    kind = "listener" if isinstance(task, ListenerTask) else "clone"
    item = runtime_queue_state.add_waiting({
        "source_type": kind if task_id else "scheduled",
        "task_id": task_id or getattr(task, "scheduled_id", None),
        "task_name": getattr(task, "name", ""),
        "source_channel": getattr(task, "source_channel", ""),
        "message_type": "video", "reason": "等待视频去水印",
    }, owner_user_id=getattr(task, "owner_user_id", None))

    phase = "等待视频处理"

    def progress(reason):
        nonlocal phase
        phase = reason
        runtime_queue_state.update_waiting(item, reason=reason)

    keep = False
    try:
        deadline = getattr(task, "video_deadline", None)
        if deadline is not None and deadline <= asyncio.get_running_loop().time():
            raise VideoError("视频处理前已超时，已为发送预留时间")
        budget = asyncio.timeout_at(deadline)
        try:
            async with budget:
                async with _worker:
                    progress("检查视频格式")
                    count = await transform(path, output, settings, progress)
        except TimeoutError as exc:
            reason = f"{phase}超时"
            if budget.expired():
                reason = f"视频处理超时，已为发送预留时间，最后进度为{phase}"
            raise VideoError(reason) from exc
        if not count:
            if settings.method in ("text", "fixed"):
                return path, "未匹配指定文字，保留原片" if settings.target_text else "未识别到文字水印，保留原片"
            return path, "未识别到固定水印，保留原片"
        prepared.setdefault("_watermark_outputs", []).append(str(output))
        keep = True
        coverage = f"，{count.coverage}" if hasattr(count, "coverage") else ""
        return str(output), f"视频已处理 {count} 处水印{coverage}，用时 {time.monotonic() - start:.1f} 秒"
    except Exception as exc:
        reason = str(exc) if isinstance(exc, VideoError) else "视频处理异常"
        if settings.failure == "original":
            return path, f"去水印失败（{reason}），保留原片"
        return None, f"去水印失败（{reason}），已跳过视频"
    finally:
        runtime_queue_state.remove_waiting(item)
        if not keep:
            safe_remove(output)


async def prepare_videos(prepared, task):
    files = _videos(prepared, task)
    if not files:
        return False
    key = _key(task)
    cache = prepared.setdefault("_watermark_results", {})
    if key in cache:
        return False
    settings = WatermarkSettings.model_validate(_config(task))
    results = {}
    for path in dict.fromkeys(files):
        results[path] = await _process(path, task, prepared, settings)
    cache[key] = results
    return True


def apply_video_results(view, task):
    if not _videos(view, task):
        return view
    results = view.get("_watermark_results", {}).get(_key(task))
    if not results:
        # A newly enabled rule will be prepared when the queue guard runs.
        return view
    remaining, messages = [], []
    for path in view["files"]:
        if str(path) not in results:
            remaining.append(path)
            continue
        output, message = results[str(path)]
        messages.append(message)
        if output is None:
            view["_media_removed_files"].append(path)
        else:
            remaining.append(output)
    view["files"] = remaining
    view["_video_processed"] = True
    view["type"] = "album" if len(remaining) > 1 else "single" if remaining else "text"
    view["_media_filter_blocked"] = not remaining and not (view.get("text") or "").strip()
    previous = view.get("_image_removal_message")
    if previous:
        messages.insert(0, previous)
    if view["_media_filter_blocked"]:
        messages.append("没有剩余内容，已跳过")
    elif view["_media_removed_files"]:
        messages.append(f"保留 {len(remaining)} 个媒体" if remaining else "保留文字")
    view["_media_filter_message"] = "；".join(messages)
    return view


async def send_with_video_refresh(queue, source, *args, **kwargs):
    """If settings changed during a queue wait, release its lock before reprocessing."""
    for attempt in range(3):
        result = await queue.send(*args, **kwargs)
        if not isinstance(result, dict) or not result.get("reprepare_video"):
            return result
        if attempt < 2:
            await prepare_videos(source, kwargs["state"]["task"])
    return False
