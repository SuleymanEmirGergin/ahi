import pytest

from vekalet.channels import OwnerInbound
from vekalet.channels.dialog360 import Dialog360Channel
from vekalet.channels.meta import MetaChannel
from vekalet.channels.telegram import TelegramChannel


def d360_text(sender, text):
    return {"entry": [{"changes": [{"field": "messages", "value": {"messages": [
        {"from": sender, "id": "wamid.1", "type": "text", "text": {"body": text}}]}}]}]}


def d360_voice(sender, ref):
    return {"entry": [{"changes": [{"field": "messages", "value": {"messages": [
        {"from": sender, "id": "wamid.2", "type": "audio",
         "audio": {"id": ref, "mime_type": "audio/ogg; codecs=opus", "voice": True}}]}}]}]}


def tg_text(sender, text):
    return {"update_id": 1, "message": {"from": {"id": int(sender)}, "chat": {"id": int(sender)},
                                        "text": text}}


def tg_voice(sender, ref):
    return {"update_id": 2, "message": {"from": {"id": int(sender)}, "chat": {"id": int(sender)},
                                        "voice": {"file_id": ref, "mime_type": "audio/ogg"}}}


CHANNELS = [(Dialog360Channel(api_key="k", owner_id="111"), d360_text, d360_voice),
            (TelegramChannel(token="t", owner_id="111"), tg_text, tg_voice),
            (MetaChannel(token="m", phone_number_id="PNID", owner_id="111"), d360_text, d360_voice)]


@pytest.mark.parametrize("ch,text_update,voice_update", CHANNELS)
def test_parse_ignores_other_senders(ch, text_update, voice_update):
    assert ch.parse(text_update(sender="999", text="dur")) is None


@pytest.mark.parametrize("ch,text_update,voice_update", CHANNELS)
def test_parse_text_and_voice(ch, text_update, voice_update):
    assert ch.parse(text_update(sender="111", text="evet")) == OwnerInbound("111", "evet", None)
    got = ch.parse(voice_update(sender="111", ref="F1"))
    assert got.audio_ref == "F1" and got.text is None


def test_d360_status_event_is_ignored():
    status = {"entry": [{"changes": [{"field": "messages", "value": {"statuses": [
        {"id": "wamid.1", "recipient_id": "111", "status": "read"}]}}]}]}
    assert Dialog360Channel(api_key="k", owner_id="111").parse(status) is None


# Meta's own Cloud API: Bearer token, phone number id in the path, two-step media download
from functools import partial  # noqa: E402

import httpx  # noqa: E402

from vekalet.channels import meta  # noqa: E402


def _meta_with(monkeypatch, handler):
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)
    monkeypatch.setattr(meta.httpx, "AsyncClient",
                        partial(httpx.AsyncClient, transport=httpx.MockTransport(record)))
    return MetaChannel(token="TOKEN9", phone_number_id="PNID", owner_id="905551112233"), seen


async def test_meta_send(monkeypatch):
    ch, seen = _meta_with(monkeypatch, lambda r: httpx.Response(200, json={"messages": []}))
    await ch.send("Yeni sipariş")
    r = seen[0]
    assert r.url.path.endswith("/PNID/messages") and r.headers["authorization"] == "Bearer TOKEN9"
    body = __import__("json").loads(r.content)
    assert body["to"] == "905551112233" and body["text"]["body"] == "Yeni sipariş"


async def test_meta_fetch_audio_two_steps(monkeypatch):
    def handler(r):
        if r.url.path.endswith("/MEDIA1"):
            return httpx.Response(200, json={"url": "https://lookaside.example/x?y=1",
                                             "mime_type": "audio/ogg; codecs=opus"})
        return httpx.Response(200, content=b"OGG")
    ch, seen = _meta_with(monkeypatch, handler)
    assert await ch.fetch_audio("MEDIA1") == (b"OGG", "audio/ogg; codecs=opus")
    assert all(r.headers["authorization"] == "Bearer TOKEN9" for r in seen)


async def test_meta_error_hides_token(monkeypatch):
    ch, _ = _meta_with(monkeypatch, lambda r: httpx.Response(401))
    with pytest.raises(RuntimeError) as e:
        await ch.send("x")
    assert "TOKEN9" not in str(e.value) and e.value.__cause__ is None


def test_meta_webhook_verification(monkeypatch):
    monkeypatch.setenv("CUSTOMER_HASH_SALT", "x")
    from fastapi.testclient import TestClient

    from vekalet.app import app, settings
    c = TestClient(app)  # no lifespan: the check needs no database
    q = {"hub.mode": "subscribe", "hub.challenge": "1234"}
    ok = c.get(f"/hooks/owner/{settings.owner_hook_token}",
               params={**q, "hub.verify_token": settings.owner_hook_token})
    assert ok.status_code == 200 and ok.text == "1234"
    assert c.get(f"/hooks/owner/{settings.owner_hook_token}",
                 params={**q, "hub.verify_token": "wrong"}).status_code == 403
    assert c.get("/hooks/owner/wrong", params={**q, "hub.verify_token": "wrong"}).status_code == 404
