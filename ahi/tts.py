"""Spoken replies to the owner's voice notes: Wiro's EMA Lightning Turkish TTS, sent as OGG/Opus.

The text always goes first; the voice note is a best-effort extra, so a slow or failed TTS run
never costs the owner the answer.
"""
import asyncio
import hashlib
import hmac
import io
import logging
import time
from collections.abc import Awaitable, Callable

import av
import httpx

log = logging.getLogger(__name__)
WIRO = "https://api.wiro.ai/v1"
MODEL = "canberkkkkkk/ema-lightning"
POLL_S, MAX_WAIT_S = 0.5, 30


def _headers(api_key: str) -> dict:
    key, _, secret = api_key.partition(":")
    if not secret:
        return {"x-api-key": key}
    nonce = str(int(time.time()))
    sig = hmac.new(key.encode(), (secret + nonce).encode(), hashlib.sha256).hexdigest()
    return {"x-api-key": key, "x-nonce": nonce, "x-signature": sig}


def to_voice_note(audio: bytes) -> bytes:
    """Any audio -> mono 48 kHz OGG/Opus, the only format WhatsApp shows as a voice note."""
    out = io.BytesIO()
    with av.open(io.BytesIO(audio)) as src, av.open(out, "w", format="ogg") as dst:
        stream = dst.add_stream("libopus", rate=48000, layout="mono")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=48000)
        for frame in src.decode(audio=0):
            for f in resampler.resample(frame):
                for p in stream.encode(f):
                    dst.mux(p)
        for f in resampler.resample(None):
            for p in stream.encode(f):
                dst.mux(p)
        for p in stream.encode(None):
            dst.mux(p)
    return out.getvalue()


async def synthesize(text: str, api_key: str) -> bytes:
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(f"{WIRO}/Run/{MODEL}", headers=_headers(api_key),
                         json={"prompt": text, "sampleRate": "48000"})
        r.raise_for_status()
        token = r.json()["socketaccesstoken"]
        deadline = time.monotonic() + MAX_WAIT_S
        while time.monotonic() < deadline:
            await asyncio.sleep(POLL_S)
            d = await c.post(f"{WIRO}/Task/Detail", headers=_headers(api_key),
                             json={"tasktoken": token})
            d.raise_for_status()
            task = d.json()["tasklist"][0]
            if task.get("status") in ("task_postprocess_end", "task_cancel"):
                if str(task.get("pexit")) != "0" or not task.get("outputs"):
                    raise RuntimeError(f"tts task failed: pexit {task.get('pexit')}")
                audio = await c.get(task["outputs"][0]["url"])
                audio.raise_for_status()
                return await asyncio.to_thread(to_voice_note, audio.content)
    raise TimeoutError("tts task did not finish in time")


class VoiceReply:
    """Wraps the owner channel for one voice-note turn: every reply also goes out as speech."""

    def __init__(self, inner, speak: Callable[[str], Awaitable[bytes]]):
        self.inner, self.speak = inner, speak

    async def send(self, text: str) -> None:
        await self.inner.send(text)
        try:
            await self.inner.send_audio(await self.speak(text))
        except Exception:
            log.exception("voice reply failed, the owner got the text")

    def __getattr__(self, name):  # parse, fetch_audio: unchanged
        return getattr(self.inner, name)
