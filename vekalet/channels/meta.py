"""WhatsApp through Meta's own Cloud API (a developer app's free test number).

Same webhook shape as 360dialog, so parsing is shared. Unlike the 360dialog sandbox, inbound
voice notes can be downloaded: media id -> short-lived URL -> bytes, both with the Bearer token.
Free-form text reaches the owner only within 24 hours of his last message to the number.
"""
import httpx

from vekalet.channels import MAX_TEXT
from vekalet.channels.dialog360 import Dialog360Channel
from vekalet.channels.telegram import _safe

GRAPH = "https://graph.facebook.com/v23.0"


class MetaChannel(Dialog360Channel):
    def __init__(self, token: str, phone_number_id: str, owner_id: str):
        self.token, self.phone_number_id, self.owner_id = token, phone_number_id, owner_id

    def _auth(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}

    async def send(self, text: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post(f"{GRAPH}/{self.phone_number_id}/messages", headers=self._auth(),
                                 json={"messaging_product": "whatsapp", "recipient_type": "individual",
                                       "to": self.owner_id, "type": "text",
                                       "text": {"body": text[:MAX_TEXT]}})
                r.raise_for_status()
        except httpx.HTTPError as e:
            raise _safe(e) from None

    async def fetch_audio(self, ref: str) -> tuple[bytes, str]:
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.get(f"{GRAPH}/{ref}", headers=self._auth())
                r.raise_for_status()
                info = r.json()
                audio = await c.get(info["url"], headers=self._auth(), follow_redirects=True)
                audio.raise_for_status()
                return audio.content, info.get("mime_type", "audio/ogg")
        except httpx.HTTPError as e:
            raise _safe(e) from None
