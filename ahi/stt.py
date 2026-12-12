"""Speech to text with faster-whisper, run locally: no per-call cost, Turkish forced."""
import asyncio
import io
import re
from functools import cache

MODEL_SIZE = "small"


@cache
def _model():
    from faster_whisper import WhisperModel  # heavy import, only when a voice note arrives
    return WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8")


def _run(audio: bytes) -> str:
    segments, _ = _model().transcribe(io.BytesIO(audio), language="tr", vad_filter=True)
    text = " ".join(s.text.strip() for s in segments).strip()
    return text if re.search(r"\w", text) else ""  # silence or noise comes back as punctuation


async def transcribe(audio: bytes, mime: str) -> str:
    """Empty string when nothing understandable was said."""
    if not audio:
        return ""
    return await asyncio.to_thread(_run, audio)
