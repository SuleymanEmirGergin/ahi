import pytest

from vekalet.channels import OwnerInbound
from vekalet.channels.dialog360 import Dialog360Channel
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
            (TelegramChannel(token="t", owner_id="111"), tg_text, tg_voice)]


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
