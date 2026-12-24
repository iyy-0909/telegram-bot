"""Local voice transcription from uncompressed browser audio, no remote inference."""
from functools import lru_cache
import os
import threading

MAX_AUDIO = 16000 * 2 * 300  # mono, signed 16-bit PCM, 5 minutes
_worker = threading.Lock()


@lru_cache(maxsize=1)
def _model():
    from faster_whisper import WhisperModel

    return WhisperModel(
        os.getenv("WHISPER_MODEL_DIR", "/opt/whisper-base"),
        device="cpu", compute_type="int8", cpu_threads=2, local_files_only=True,
    )


def transcribe(pcm):
    import numpy as np

    samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    if samples.size < 4000 or np.max(np.abs(samples)) < 0.002:
        return ""
    # A cancelled ASGI task must not free the slot while native inference is still running.
    if not _worker.acquire(blocking=False):
        raise BlockingIOError
    try:
        segments, _ = _model().transcribe(
            samples, vad_filter=True, beam_size=2, condition_on_previous_text=False,
            vad_parameters={"min_silence_duration_ms": 650},
        )
        return "\n".join(
            seg.text.strip() for seg in segments
            if seg.text.strip() and seg.no_speech_prob < 0.65 and seg.avg_logprob > -1.0
        )[:8000]
    finally:
        _worker.release()
