"""The owner's chat channel: one phone, one person, who sets the mandate and answers requests."""
MAX_TEXT = 3500  # Telegram refuses messages over 4096 characters

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class OwnerInbound:
    sender: str
    text: str | None
    audio_ref: str | None


class OwnerChannel(Protocol):
    async def send(self, text: str) -> None: ...
    def parse(self, payload: dict) -> OwnerInbound | None: ...
    async def fetch_audio(self, ref: str) -> tuple[bytes, str]: ...


@dataclass
class FakeOwnerChannel:
    sent: list[str] = field(default_factory=list)
    audio: dict[str, tuple[bytes, str]] = field(default_factory=dict)
    voice: list[bytes] = field(default_factory=list)
    to: list[tuple[str, str]] = field(default_factory=list)  # messages to customers

    async def send(self, text: str) -> None:
        self.sent.append(text)

    async def send_to(self, to: str, text: str) -> None:
        self.to.append((to, text))

    async def send_audio(self, ogg: bytes) -> None:
        self.voice.append(ogg)

    def parse(self, payload: dict) -> OwnerInbound | None:
        return OwnerInbound(payload["sender"], payload.get("text"), payload.get("audio_ref"))

    async def fetch_audio(self, ref: str) -> tuple[bytes, str]:
        return self.audio.get(ref, (b"", "audio/ogg"))
