"""Telegram Bot API: unlimited and free, and voice notes can be downloaded."""
import httpx

from vekalet.channels import OwnerInbound

API = "https://api.telegram.org"


class TelegramChannel:
    def __init__(self, token: str, owner_id: str):
        self.token, self.owner_id = token, owner_id

    async def send(self, text: str) -> None:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(f"{API}/bot{self.token}/sendMessage",
                             json={"chat_id": self.owner_id, "text": text})
            r.raise_for_status()

    def parse(self, payload: dict) -> OwnerInbound | None:
        m = payload.get("message") or {}
        sender = str((m.get("from") or {}).get("id", ""))
        if sender != self.owner_id:
            return None
        if "text" in m:
            return OwnerInbound(sender, m["text"], None)
        media = m.get("voice") or m.get("audio")
        return OwnerInbound(sender, None, media["file_id"]) if media else None

    async def fetch_audio(self, ref: str) -> tuple[bytes, str]:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.get(f"{API}/bot{self.token}/getFile", params={"file_id": ref})
            r.raise_for_status()
            path = r.json()["result"]["file_path"]
            audio = await c.get(f"{API}/file/bot{self.token}/{path}")
            audio.raise_for_status()
            return audio.content, "audio/ogg"
