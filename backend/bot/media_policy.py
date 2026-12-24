"""Select outgoing media without changing shared downloads or source messages."""

import asyncio
import os

from bot.video_policy import apply_video_results, prepare_videos, video_enabled
from bot.chat_screenshot_filter import find_chat_screenshot_files
from bot.qr_filter import find_qr_code_files, should_scan_file


def media_filter_enabled(task):
    return (getattr(task, "filter_qr_code", True)
            or getattr(task, "filter_chat_screenshot", False)
            or video_enabled(task))


async def scan_task_media(prepared, task, *, include_video=True):
    """Cache classifications, never a task's removal decision, on the shared download."""
    files = prepared.get("_media_original_files", prepared.get("files")) or []
    scanned = False
    for enabled, key, scanner in (
        (getattr(task, "filter_qr_code", True), "_qr_code_files", find_qr_code_files),
        (getattr(task, "filter_chat_screenshot", False), "_chat_screenshot_files", find_chat_screenshot_files),
    ):
        if enabled and key not in prepared:
            prepared[key] = await asyncio.to_thread(scanner, files) if files else []
            scanned = True
    if include_video and await prepare_videos(prepared, task):
        scanned = True
    return scanned


def filter_task_media(prepared, task):
    view = filter_media(
        prepared,
        qr_enabled=getattr(task, "filter_qr_code", True),
        chat_enabled=getattr(task, "filter_chat_screenshot", False),
    )
    apply_video_results(view, task)
    # Task settings and files for other deliveries stay on the shared download.
    view.pop("_watermark_results", None)
    view.pop("_watermark_outputs", None)
    return view


def _file_key(path):
    return os.path.normcase(os.path.normpath(str(path)))


def filter_media(prepared, *, qr_enabled=True, chat_enabled=False):
    """Remove detected images from this delivery only, keeping the caption."""
    view = dict(prepared)
    files = list(prepared.get("_media_original_files", prepared.get("files") or []))
    original_type = prepared.get("_media_original_type", prepared.get("type"))
    view.update(
        files=list(files),
        _media_original_files=files,
        _media_original_type=original_type,
        _media_filter_blocked=False,
        _image_removal_message="",
        _video_processed=False,
        _media_filter_message="",
        _media_removed_files=[],
    )
    if original_type is not None:
        view["type"] = original_type
    qr = {_file_key(p) for p in prepared.get("_qr_code_files", ())} if qr_enabled else set()
    chat = {_file_key(p) for p in prepared.get("_chat_screenshot_files", ())} if chat_enabled else set()
    if not qr and not chat:
        return view

    remaining, removed = [], []
    counts = {"二维码图片": 0, "聊天记录图片": 0, "含二维码的聊天记录图片": 0}
    for path in files:
        key = _file_key(path)
        if not should_scan_file(path) or (key not in qr and key not in chat):
            remaining.append(path)
            continue
        removed.append(path)
        if key in qr and key in chat:
            counts["含二维码的聊天记录图片"] += 1
        elif key in qr:
            counts["二维码图片"] += 1
        else:
            counts["聊天记录图片"] += 1
    if not removed:
        return view
    view["files"] = remaining
    view["_media_removed_files"] = removed
    message = "已移除 " + "、".join(f"{n} 张{kind}" for kind, n in counts.items() if n)
    view["_image_removal_message"] = message
    if remaining:
        view["type"] = "album" if len(remaining) >= 2 else "single"
        view["_media_filter_message"] = f"{message}，保留 {len(remaining)} 个媒体"
    else:
        view["type"] = "text"
        view["_media_filter_blocked"] = not (view.get("text") or "").strip()
        view["_media_filter_message"] = message + (
            "，没有剩余内容，已跳过" if view["_media_filter_blocked"] else "，保留文字"
        )
    return view


def is_empty_caption(result, raw_text):
    """Never override an explicit keyword, cleanup or AI filtering decision."""
    return (
        result.get("blocked")
        and result.get("reason") == "empty_after_process"
        and not (raw_text or "").strip()
    )
