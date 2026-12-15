"""Select outgoing media without changing shared downloads or source messages."""

import os

from bot.qr_filter import should_scan_file


def _file_key(path):
    return os.path.normcase(os.path.normpath(str(path)))


def filter_qr_media(prepared, enabled=True, qr_files=None):
    """Remove detected images from this delivery only, keeping the caption."""
    view = dict(prepared)
    files = list(prepared.get("_qr_original_files", prepared.get("files") or []))
    original_type = prepared.get("_qr_original_type", prepared.get("type"))
    detected = list(qr_files if qr_files is not None else prepared.get("_qr_code_files") or [])
    view.update(
        files=list(files),
        _qr_original_files=files,
        _qr_original_type=original_type,
        _qr_filter_blocked=False,
        _qr_filter_message="",
        _qr_removed_files=[],
    )
    if qr_files is not None or "_qr_code_files" in prepared:
        view["_qr_code_files"] = detected
    if original_type is not None:
        view["type"] = original_type
    if not enabled or not detected:
        return view

    qr_keys = {_file_key(path) for path in detected}
    removed = [path for path in files if should_scan_file(path) and _file_key(path) in qr_keys]
    if not removed:
        return view
    removed_keys = {_file_key(path) for path in removed}
    remaining = [path for path in files if _file_key(path) not in removed_keys]
    view["files"] = remaining
    view["_qr_removed_files"] = removed
    message = f"已移除 {len(removed)} 张二维码图片"
    if remaining:
        view["type"] = "album" if len(remaining) >= 2 else "single"
        view["_qr_filter_message"] = f"{message}，保留 {len(remaining)} 个媒体"
    else:
        view["type"] = "text"
        view["_qr_filter_blocked"] = not (view.get("text") or "").strip()
        view["_qr_filter_message"] = message + (
            "，没有剩余内容，已跳过" if view["_qr_filter_blocked"] else "，保留文字"
        )
    return view


def is_empty_caption(result, raw_text):
    """Never override an explicit keyword, cleanup or AI filtering decision."""
    return (
        result.get("blocked")
        and result.get("reason") == "empty_after_process"
        and not (raw_text or "").strip()
    )
