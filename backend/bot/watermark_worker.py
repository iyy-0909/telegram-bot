"""Bounded subprocess for CPU-intensive OCR and per-frame video processing."""
import sys
from pathlib import Path

import av
import cv2
import numpy as np

from bot.watermark_config import WatermarkSettings
from bot.watermark_text import plan_text
from bot.watermark_fixed import coverage, restore_frames, FixedMark


def _decoded(src, stream, width, height):
    start = None
    for frame in src.decode(stream):
        if frame.pts is None or frame.width*frame.height != width*height:
            raise ValueError("视频帧异常")
        if start is None:
            start = frame.pts
        pixels = frame.to_ndarray(format="bgr24")
        if frame.rotation:
            pixels = np.ascontiguousarray(np.rot90(pixels, frame.rotation//90))
        if pixels.shape[:2] != (height, width):
            raise ValueError("视频帧方向异常")
        yield (frame.pts-start, stream.time_base), pixels


def render(path, dest, marks, width, height, formats, max_bytes, rate):
    options = {"format_whitelist": formats, "protocol_whitelist": "file"}
    with av.open(path, options=options) as src, av.open(str(dest), "w") as out:
        stream = src.streams.video[0]
        stream.thread_count = 1
        video = out.add_stream("libx264", rate=stream.average_rate or 25)
        video.width, video.height = width + width % 2, height + height % 2
        video.pix_fmt = "yuv420p"
        video.codec_context.time_base = stream.time_base
        video.thread_count = 1
        video.options = {"crf": "20", "preset": "veryfast",
                         "maxrate": f"{rate}k", "bufsize": f"{2*rate}k"}
        frames = _decoded(src, stream, width, height)
        fixed = isinstance(marks[0], FixedMark)
        if fixed:
            frames = restore_frames(frames, marks)
        for index, ((pts, time_base), pixels) in enumerate(frames):
            if not fixed:
                for mark in marks:
                    mark.apply(pixels, float(pts * time_base))
            if width % 2 or height % 2:
                pixels = cv2.copyMakeBorder(pixels, 0, height % 2, 0, width % 2, cv2.BORDER_REPLICATE)
            cleaned = av.VideoFrame.from_ndarray(pixels, format="bgr24")
            cleaned.pts, cleaned.time_base = pts, time_base
            for packet in video.encode(cleaned):
                out.mux(packet)
            if index % 24 == 0:
                if dest.exists() and dest.stat().st_size > max_bytes:
                    raise ValueError("处理后视频过大")
                (dest.parent / "frames").write_text(str(index + 1), encoding="ascii")
        for packet in video.encode():
            out.mux(packet)


def main(path, directory, w, h, formats, max_bytes, rate):
    cv2.setNumThreads(1)
    root = Path(directory)
    settings = WatermarkSettings.model_validate_json((root / "settings.json").read_bytes())
    samples = np.load(root / "samples.npy", allow_pickle=False, mmap_mode="r")
    width, height = int(w), int(h)
    marks, _ = plan_text(samples, settings, (width, height))
    if marks:
        render(path, root / "silent.mp4", marks, width, height, formats, int(max_bytes), int(rate))
    if settings.method == "fixed":
        (root / "coverage").write_text(coverage(marks))
    (root / "count").write_text(str(sum(mark.hits > 0 for mark in marks)))


if __name__ == "__main__":
    main(*sys.argv[1:])
