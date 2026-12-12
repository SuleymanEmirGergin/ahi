"""WhatsApp through the 360dialog sandbox (Cloud API webhook shape).

The sandbox allows 25 sent messages in total and no media download, so voice notes come
through Telegram; this channel is for the stage demo.
"""
import httpx

from ahi.channels import MAX_TEXT, OwnerInbound
from ahi.channels.telegram import _safe

SANDBOX = "https://waba-sandbox.360dialog.io"


class Dialog360Channel:
    def __init__(self, api_key: str, owner_id: str, base_url: str = SANDBOX):
        self.key, self.owner_id, self.base = api_key, owner_id, base_url

    async def send(self, text: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post(f"{self.base}/v1/messages", headers={"D360-API-KEY": self.key},
                                 json={"messaging_product": "whatsapp",
                                       "recipient_type": "individual", "to": self.owner_id,
                                       "type": "text", "text": {"body": text[:MAX_TEXT]}})
                r.raise_for_status()
        except httpx.HTTPError as e:
            raise _safe(e) from None

    def parse(self, payload: dict) -> OwnerInbound | None:
        return self._parse(payload, owner=True)

    def parse_customer(self, payload: dict) -> OwnerInbound | None:
        """A message to the shop's number from anyone but the owner."""
        return self._parse(payload, owner=False)

    def _parse(self, payload: dict, owner: bool) -> OwnerInbound | None:
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                for m in (change.get("value") or {}).get("messages") or []:
                    sender = str(m.get("from") or m.get("from_user_id") or "")
                    if not sender or (sender == self.owner_id) != owner:
                        continue
                    if m.get("type") == "text":
                        return OwnerInbound(sender, (m.get("text") or {}).get("body"), None)
                    if m.get("type") in ("audio", "voice"):
                        media = m.get("audio") or m.get("voice") or {}
                        return OwnerInbound(sender, None, media.get("id"))
        return None

    async def fetch_audio(self, ref: str) -> tuple[bytes, str]:
        # shortcut: the sandbox has no media download, this works only on a real WABA number
        raise RuntimeError("360dialog sandbox cannot download media")
