"""Telegram Bot API: unlimited and free, and voice notes can be downloaded."""
import httpx

from vekalet.channels import MAX_TEXT, OwnerInbound

API = "https://api.telegram.org"


def _safe(e: httpx.HTTPError) -> RuntimeError:
    """httpx puts the URL, which holds the bot token, in its messages: keep only the status."""
    what = e.response.status_code if isinstance(e, httpx.HTTPStatusError) else type(e).__name__
    return RuntimeError(f"owner channel failed ({what})")


class TelegramChannel:
    def __init__(self, token: str, owner_id: str):
        self.token, self.owner_id = token, owner_id

    async def send(self, text: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=15) as c:
                r = await c.post(f"{API}/bot{self.token}/sendMessage",
                                 json={"chat_id": self.owner_id, "text": text[:MAX_TEXT]})
                r.raise_for_status()
        except httpx.HTTPError as e:
            raise _safe(e) from None

    def parse(self, payload: dict) -> OwnerInbound | None:
        m = payload.get("message") or {}
        sender = str((m.get("from") or {}).get("id", ""))
        if not sender or sender != self.owner_id:
            return None
        if "text" in m:
            return OwnerInbound(sender, m["text"], None)
        media = m.get("voice") or m.get("audio")
        return OwnerInbound(sender, None, media["file_id"]) if media else None

    async def fetch_audio(self, ref: str) -> tuple[bytes, str]:
        try:
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.get(f"{API}/bot{self.token}/getFile", params={"file_id": ref})
                r.raise_for_status()
                path = r.json()["result"]["file_path"]
                audio = await c.get(f"{API}/file/bot{self.token}/{path}")
                audio.raise_for_status()
                return audio.content, "audio/ogg"
        except httpx.HTTPError as e:
            raise _safe(e) from None
