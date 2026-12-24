"""Local video transform and frame preview. Only generated numeric filters enter FFmpeg."""
import asyncio
import json
import math
import shutil
import sys
import tempfile
from fractions import Fraction
from pathlib import Path

from bot.media_timeouts import MAX_RENDER, MIB, VideoTimeouts
from bot.sender import MAX_MEDIA_SIZE
from bot.local_api import RESERVE, CLOUD_LIMIT
from bot.watermark_config import crop_bounds, png_bytes
from bot.watermark_detection import detect_regions


class FixedResult(int):
    """Preserve the integer return value consumed by existing task types."""
    def __new__(cls, count, coverage):
        result = super().__new__(cls, count)
        result.coverage = coverage
        return result


class VideoError(Exception):
    """Safe to display in the task event."""


# Do not follow playlists, external URLs or embedded references while reading media.
_INPUT = ["-protocol_whitelist", "file", "-format_whitelist",
          "mov,matroska,webm,avi,mpegts,mpeg,flv,asf,ogg,mpegvideo"]
_FFMPEG = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
           "-threads", "1", "-filter_threads", "1", "-filter_complex_threads", "1"]


async def run_tool(args, timeout, *, stage="视频处理"):
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as exc:
        raise VideoError("视频处理工具不可用") from exc
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        # Drain any buffered raw frames even if the consumer was cancelled.
        await proc.communicate()
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise VideoError(f"{stage}超时（{timeout:.0f} 秒）") from exc
    if proc.returncode:
        raise VideoError("无法读取或处理视频")
    return stdout


async def _probe(path):
    timeout = min(30, 12 + math.ceil(Path(path).stat().st_size / (3 * MIB)))
    data = json.loads(await run_tool([
        "ffprobe", "-v", "error", *_INPUT, "-show_entries",
        "stream=codec_name,codec_type,width,height,duration,avg_frame_rate:stream_tags=rotate:stream_side_data=rotation:format=duration",
        "-of", "json", str(path),
    ], timeout, stage="读取视频信息"))
    streams = data.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"), None)
    if not video:
        raise VideoError("没有视频轨道")
    width, height = video["width"], video["height"]
    rotation = next((s["rotation"] for s in video.get("side_data_list", []) if "rotation" in s),
                    video.get("tags", {}).get("rotate", 0))
    if int(rotation) % 180 == 90:
        width, height = height, width
    duration = float(video.get("duration") or data.get("format", {}).get("duration", 0))
    if not math.isfinite(duration) or not 0 < duration <= 7200:
        raise VideoError("视频时长异常或超过两小时")
    if min(width, height) < 32 or max(width, height) > 8192 or width * height > 4096 * 2304:
        raise VideoError("视频尺寸超出处理范围")
    audio = [s.get("codec_name") for s in streams if s["codec_type"] == "audio"]
    try:
        fps = float(Fraction(video.get("avg_frame_rate", "0/0")))
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        fps = 0
    return width, height, duration, audio, fps if fps > 0 else 30


async def probe(path):
    return (await _probe(path))[:4]


async def sample(path, width, height, duration, edge=640, *, timeout=90, count=9):
    import numpy as np

    scale = min(1, edge / max(width, height))
    w, h = round(width * scale), round(height * scale)
    # One bounded decode, with equally spaced samples even for variable frame rates.
    pixels = await run_tool([
        *_FFMPEG, *_INPUT, "-i", str(path), "-map", "0:v:0", "-an", "-sn",
        "-vf", f"fps={count/duration:.8f},scale={w}:{h}:flags=area", "-frames:v", str(count),
        "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1",
    ], timeout, stage="视频抽帧")
    if not pixels:
        raise VideoError("未能抽取视频画面")
    return np.frombuffer(pixels, dtype=np.uint8).reshape((-1, h, w, 3))


def _box(region, width, height):
    # Align chroma for yuv420p. FFmpeg delogo samples a one-pixel outer ring.
    x = min(width-6, int(region.x * width) // 2 * 2)
    y = min(height-6, int(region.y * height) // 2 * 2)
    right = min(width, max(x+6, 2 * math.ceil((region.x + region.w) * width / 2)))
    bottom = min(height, max(y+6, 2 * math.ceil((region.y + region.h) * height / 2)))
    return x, y, right-x, bottom-y


def filters(settings, regions, width, height, workdir):
    """Shared geometry and filters for video and preview frames."""
    inputs = []
    method = settings.method
    graph = ["[0:v:0]pad=ceil(iw/2)*2:ceil(ih/2)*2,format=yuv420p[v0]"]
    width += width % 2
    height += height % 2
    if method == "crop":
        try:
            left, top, right, bottom = crop_bounds(regions)
        except ValueError as exc:
            raise VideoError(str(exc)) from exc
        x, y = 2 * math.ceil(left * width / 2), 2 * math.ceil(top * height / 2)
        w = 2 * math.floor((1 - right) * width / 2) - x
        h = 2 * math.floor((1 - bottom) * height / 2) - y
        graph.append(f"[v0]crop={w}:{h}:{x}:{y}[out]")
    else:
        for i, r in enumerate(regions):
            x, y, w, h = _box(r, width, height)
            src = f"[v{i}]"
            dst = "[out]" if i == len(regions) - 1 else f"[v{i+1}]"
            if method == "repair":
                # Include the boundary, so very small and edge-aligned boxes also work.
                l, t = max(1, x - 1), max(1, y - 1)
                rw, rh = min(width-1, x+w+1) - l, min(height-1, y+h+1) - t
                graph.append(f"{src}delogo=x={l}:y={t}:w={rw}:h={rh}{dst}")
            elif method == "blur":
                radius = max(1, min(24, min(w, h) // 5))
                graph.extend([f"{src}split[base{i}][part{i}]",
                              f"[part{i}]crop={w}:{h}:{x}:{y},boxblur={radius}:3[blur{i}]",
                              f"[base{i}][blur{i}]overlay={x}:{y}{dst}"])
            else:
                logo = workdir / "mark.png"
                if not inputs:
                    # Client renders the overlay onto an opaque canvas before saving.
                    logo.write_bytes(png_bytes(settings.replacement, 512))
                inputs += ["-threads", "1", "-f", "image2", "-i", str(logo)]
                graph.extend([f"[{i+1}:v]format=rgb24,scale={w}:{h}[mark{i}]",
                              f"{src}[mark{i}]overlay={x}:{y}{dst}"])
    return [*inputs, "-filter_complex", ";".join(graph), "-map", "[out]"]


async def _run_text_worker(args, root, progress, *, stall=90, limit=600, interval=4):
    """Let busy workers finish. A frozen decoder must still release the only slot."""
    clock = asyncio.get_running_loop().time
    start = last_change = clock()
    marker = root / "frames"
    completed = 0
    # Renew only on a new frame count. The subprocess always has its own hard stop.
    ceiling = min(MAX_RENDER, limit * 2)
    deadline = start + limit
    job = asyncio.create_task(run_tool(args, ceiling, stage="文字去水印处理"))
    try:
        while not job.done():
            wait = min(interval, deadline - clock(), last_change + stall - clock())
            if (await asyncio.wait([job], timeout=max(0, wait)))[0]:
                break
            try:
                count = int(marker.read_text())
            except (FileNotFoundError, ValueError):
                # The worker may still be recognising the text or updating the counter.
                count = 0
            now = clock()
            if count > completed:
                completed, last_change = count, now
                progress(f"正在修复文字水印，已处理 {count} 帧")
            if now - last_change >= stall:
                phase = f"逐帧修复（已处理 {completed} 帧）" if completed else "文字识别或首批画面处理"
                raise VideoError(f"{phase}超时，{stall:g} 秒无进展")
            if now >= deadline:
                if not completed or deadline >= start + ceiling:
                    raise VideoError(f"文字去水印处理超时，已处理 {completed} 帧")
                deadline = min(start + ceiling, now + stall)
                progress(f"视频仍在处理，已延长时限，已处理 {completed} 帧")
        await job
    finally:
        if not job.done():
            job.cancel()
            # Wait for run_tool to reap its child before removing the temporary directory.
            await asyncio.gather(job, return_exceptions=True)


def _rate_budget(duration, audio):
    # Keep CRF for normal scenes. VBV leaves room for audio, the MP4 index
    # and encoder bursts even for a two-hour source close to the upload limit.
    total = int(0.92 * MAX_MEDIA_SIZE * 8 / max(duration, 1) / 1000)
    return min(120000, max(256, total - len(audio) * 160))


def _audio_args(audio, duration):
    if duration > 300 or not all(c == "aac" for c in audio):
        return ["-c:a", "aac", "-b:a", "128k"]
    return ["-c:a", "copy"]


async def _text_video(path, output, settings, progress, width, height, duration, audio, limits):
    import numpy as np

    progress("抽帧识别文字水印")
    # Thin outlines need pixel-aligned samples when the user supplied a fixed target.
    fixed = settings.mode == "manual" and settings.target_text
    if settings.method == "fixed":
        # Preserve thin stroke edges at 1080p. Limit raw samples to ~96 MiB.
        edge = min(1920, max(width, height))
        area = width * height * (edge / max(width, height)) ** 2
        count = max(9, min(25, int(32 * MIB / area)))
        frames = await sample(path, width, height, duration, edge=edge, timeout=limits.sample, count=count)
    else:
        frames = await sample(path, width, height, duration, edge=1280 if fixed else 960, timeout=limits.sample)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        root = Path(folder)
        await asyncio.to_thread(np.save, root / "samples.npy", frames, allow_pickle=False)
        (root / "settings.json").write_text(settings.model_dump_json(), encoding="utf8")
        progress(f"匹配并修复文字水印，初始时限 {limits.render} 秒")
        await _run_text_worker([
            sys.executable, "-m", "bot.watermark_worker", str(path), folder,
            str(width), str(height), _INPUT[-1], str(MAX_MEDIA_SIZE), str(_rate_budget(duration, audio)),
        ], root, progress, stall=limits.stall, limit=limits.render)
        count = int((root / "count").read_text())
        if settings.method == "fixed" and count:
            count = FixedResult(count, (root / "coverage").read_text())
        if not count:
            return 0
        progress("合并音轨")
        await run_tool([
            *_FFMPEG, *_INPUT, "-i", str(root / "silent.mp4"), *_INPUT, "-i", str(path),
            "-map", "0:v:0", "-map", "1:a?", "-map_metadata", "-1", "-map_chapters", "-1",
            "-c:v", "copy", *_audio_args(audio, duration),
            "-movflags", "+faststart", "-fs", str(MAX_MEDIA_SIZE + 1), str(output),
        ], limits.mux, stage="合并音轨")
        return count


async def transform(path, output, settings, progress):
    path, output = Path(path).resolve(), Path(output).resolve()
    width, height, duration, audio, fps = await _probe(path)
    size = path.stat().st_size
    if size > MAX_MEDIA_SIZE:
        raise VideoError("源视频超过 2000 MB")
    if size > CLOUD_LIMIT:
        if shutil.disk_usage(output.parent).free < RESERVE + 2 * min(MAX_MEDIA_SIZE, 3 * size):
            raise VideoError("视频处理磁盘空间不足")
    limits = VideoTimeouts.estimate(size, width, height, duration, fps, settings)
    if settings.method in ("text", "fixed"):
        count = await _text_video(path, output, settings, progress, width, height, duration, audio, limits)
        if not count:
            return 0
    else:
        regions = settings.regions
        if settings.mode == "auto":
            progress("抽帧识别固定水印")
            frames = await sample(path, width, height, duration, timeout=limits.sample)
            regions = await asyncio.to_thread(detect_regions, frames)
            if not regions:
                return 0
        progress(f"正在处理 {len(regions)} 处水印")
        with tempfile.TemporaryDirectory(dir=output.parent) as folder:
            graph = filters(settings, regions, width, height, Path(folder))
            rate = _rate_budget(duration, audio)
            await run_tool([
                *_FFMPEG, *_INPUT, "-i", str(path), *graph, "-map", "0:a?", "-map_metadata", "-1",
                "-map_chapters", "-1", "-c:v", "libx264", "-threads", "1", "-preset", "veryfast",
                "-crf", "20", "-maxrate", f"{rate}k", "-bufsize", f"{2*rate}k",
                "-pix_fmt", "yuv420p", *_audio_args(audio, duration),
                "-movflags", "+faststart", "-fs", str(MAX_MEDIA_SIZE + 1), str(output),
            ], limits.render, stage="视频画面处理")
        count = len(regions)
    progress("检查视频大小、时长和音轨")
    if not output.is_file() or not 0 < output.stat().st_size <= MAX_MEDIA_SIZE:
        raise VideoError("处理后文件为空或超过 2000 MB")
    ow, oh, seconds, tracks = await probe(output)
    if len(tracks) != len(audio) or abs(seconds - duration) > 0.5:
        raise VideoError("处理后视频时长或音轨异常")
    if settings.method != "crop" and (ow, oh) != (width + width % 2, height + height % 2):
        raise VideoError("处理后视频尺寸异常")
    return count


async def preview_frame(frame, settings, regions):
    import cv2

    height, width = frame.shape[:2]
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        cv2.imwrite(str(root / "source.png"), frame)
        graph = filters(settings, regions, width, height, root)
        return await run_tool([*_FFMPEG, "-f", "image2", "-i", str(root / "source.png"),
                               *graph, "-frames:v", "1", "-threads", "1",
                               "-c:v", "png", "-f", "image2pipe", "pipe:1"], 10)


async def preview_clip(frames, settings, regions, fmt):
    """Encode a short, muted clip. Text frames are already restored by the shared plan."""

    height, width = frames[0].shape[:2]
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source = root / "frames.bgr"
        dest = root / ("preview." + fmt)

        def write_frames():
            with source.open("wb") as stream:
                for frame in frames:
                    stream.write(frame.tobytes())

        await asyncio.to_thread(write_frames)
        graph = (["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"] if settings.method in ("text", "fixed")
                 else filters(settings, regions, width, height, root))
        codec = (["-c:v", "libx264", "-preset", "veryfast", "-crf", "19"] if fmt == "mp4"
                 else ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "6", "-b:v", "0", "-crf", "26"])
        await run_tool([*_FFMPEG, "-f", "rawvideo", "-pixel_format", "bgr24", "-video_size",
                        f"{width}x{height}", "-framerate", "8", "-i", str(source), *graph,
                        *codec, "-threads", "1", "-pix_fmt", "yuv420p", "-an", str(dest)], 15)
        return dest.read_bytes()
