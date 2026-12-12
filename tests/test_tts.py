import io
import json
from functools import partial

import av
import httpx
import numpy as np

from ahi import tts
from ahi.channels import FakeOwnerChannel, meta
from ahi.channels.meta import MetaChannel


def wav(seconds=0.5, rate=24000) -> bytes:
    buf = io.BytesIO()
    with av.open(buf, "w", format="wav") as out:
        s = out.add_stream("pcm_s16le", rate=rate, layout="mono")
        t = np.arange(int(rate * seconds)) / rate
        f = av.AudioFrame.from_ndarray(
            (0.3 * np.sin(2 * np.pi * 300 * t) * 32767).astype("int16").reshape(1, -1),
            format="s16", layout="mono")
        f.rate = rate
        for p in [*s.encode(f), *s.encode(None)]:
            out.mux(p)
    return buf.getvalue()


def test_voice_note_is_ogg_opus_mono():
    ogg = tts.to_voice_note(wav())
    with av.open(io.BytesIO(ogg)) as c:
        a = c.streams.audio[0]
        assert (c.format.name, a.codec_context.name, a.channels, a.rate) == ("ogg", "opus", 1, 48000)


def test_signed_headers_never_carry_the_secret():
    h = tts._headers("KEY:SECRET")
    assert h["x-api-key"] == "KEY" and "SECRET" not in json.dumps(h)
    assert tts._headers("KEY") == {"x-api-key": "KEY"}


async def test_synthesize_runs_polls_and_converts(monkeypatch):
    calls = []

    def handler(r: httpx.Request):
        calls.append(r.url.path)
        if r.url.path.endswith("/Run/canberkkkkkk/ema-lightning"):
            assert json.loads(r.content)["prompt"] == "Tamam, olur dedim."
            return httpx.Response(200, json={"result": True, "socketaccesstoken": "T1"})
        if r.url.path.endswith("/Task/Detail"):
            done = sum(p.endswith("/Task/Detail") for p in calls) > 1
            return httpx.Response(200, json={"tasklist": [
                {"status": "task_postprocess_end", "pexit": "0",
                 "outputs": [{"url": "https://cdn.example/0.mp3"}]} if done
                else {"status": "task_running", "pexit": None, "outputs": []}]})
        return httpx.Response(200, content=wav())

    monkeypatch.setattr(tts.httpx, "AsyncClient",
                        partial(httpx.AsyncClient, transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(tts, "POLL_S", 0)
    ogg = await tts.synthesize("Tamam, olur dedim.", "KEY:SECRET")
    assert ogg[:4] == b"OggS" and calls[-1] == "/0.mp3"


async def test_meta_send_audio_uploads_then_sends(monkeypatch):
    seen = []

    def handler(r: httpx.Request):
        seen.append(r)
        if r.url.path.endswith("/media"):
            return httpx.Response(200, json={"id": "MEDIA1"})
        return httpx.Response(200, json={"messages": []})

    monkeypatch.setattr(meta.httpx, "AsyncClient",
                        partial(httpx.AsyncClient, transport=httpx.MockTransport(handler)))
    await MetaChannel("TOKEN9", "PNID", "905551112233").send_audio(b"OggS...")
    up, msg = seen
    assert up.url.path.endswith("/PNID/media") and b"OggS..." in up.content
    assert json.loads(msg.content)["audio"] == {"id": "MEDIA1"}
    assert json.loads(msg.content)["to"] == "905551112233"


async def test_voice_reply_sends_text_then_voice():
    ch = FakeOwnerChannel()

    async def speak(text):
        return b"OGG:" + text.encode()

    await tts.VoiceReply(ch, speak).send("Durdum.")
    assert ch.sent == ["Durdum."] and ch.voice == [b"OGG:Durdum."]


async def test_voice_reply_failure_still_delivers_text():
    ch = FakeOwnerChannel()

    async def speak(text):
        raise TimeoutError

    await tts.VoiceReply(ch, speak).send("Durdum.")
    assert ch.sent == ["Durdum."] and ch.voice == []


def test_wiro_key_and_secret_can_come_as_two_variables(monkeypatch):
    from ahi.settings import VSettings
    monkeypatch.setenv("CUSTOMER_HASH_SALT", "x")
    monkeypatch.setenv("WIRO_API_KEY", "KEY")
    monkeypatch.delenv("WIRO_API_SECRET", raising=False)
    assert VSettings().wiro_credentials() == "KEY"
    monkeypatch.setenv("WIRO_API_SECRET", "SECRET")
    assert VSettings().wiro_credentials() == "KEY:SECRET"
    monkeypatch.setenv("WIRO_API_KEY", "KEY:OTHER")  # already paired: left alone
    assert VSettings().wiro_credentials() == "KEY:OTHER"
