"""Bounded timeouts in seconds for one transfer or one stage of a video job."""
from dataclasses import dataclass
from math import ceil
from os.path import getsize

MIB = 1024 * 1024
DEFAULT_TRANSFER = 180
CONNECT_TIMEOUT = 30
MAX_RENDER = 8 * 3600
# Includes time spent waiting for the shared CPU slot, across all videos in a post.
MAX_POST_PROCESSING = 10 * 3600


def download_seconds(size):
    if not size or size < 0:
        return DEFAULT_TRANSFER
    # One minute for setup and transient network stalls, then 256 KiB/s.
    return min(8100, 60 + ceil(size * 4 / MIB))


def upload_seconds(size):
    # Allow the normal Bot API response window plus 2 seconds per MiB uploaded.
    return min(12 * 3600, DEFAULT_TRANSFER + ceil(max(0, size or 0) * 2 / MIB))


def files_upload_seconds(paths):
    try:
        return upload_seconds(sum(getsize(path) for path in paths))
    except OSError:
        # File availability and errors are handled by the sending transport.
        return DEFAULT_TRANSFER


@dataclass(frozen=True)
class VideoTimeouts:
    sample: int
    render: int
    stall: int
    mux: int

    @classmethod
    def estimate(cls, size, width, height, duration, fps, settings):
        # Duration and decoded pixels matter even for highly compressed sources.
        mib = min(2000, max(0, size / MIB))
        pixels = width * height / (1280 * 720)
        work = duration * max(0.5, min(fps, 120) / 30) * max(0.5, pixels ** 0.7)
        if settings.method in ("text", "fixed"):
            area = sum(r.w * r.h for r in settings.regions) if settings.mode == "manual" else 0.25
            # OCR plus colour restoration and motion compensation on the selected pixels.
            render = 120 + 6 * mib + work * (7 + 16 * min(1, area))
        else:
            render = 60 + 4 * mib + work * (4 if settings.method == "repair" else 3)
        return cls(
            sample=min(3600, ceil(90 + mib + work * 0.35)),
            render=min(MAX_RENDER, ceil(render)),
            stall=min(240, ceil(90 + mib + pixels * 10)),
            mux=min(1800, ceil(90 + 2 * mib + duration * 0.1)),
        )
