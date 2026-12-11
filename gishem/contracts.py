import hashlib
from datetime import date, datetime, time
from decimal import Decimal
from typing import Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

Intent = Literal["question", "booking", "yes", "no", "complaint", "opt_out", "human", "other"]
Lang = Literal["tr", "en"]
# confirm: the payment confirmation after a verified sale (orders.apply_sale), template only;
# notice: a WhatsApp conversation's first message, the fixed wa_notice template;
# staff_reply: venue staff writing from the panel inbox during an open handoff
ActionKind = Literal["reply", "send_link", "handoff_notice", "confirm", "notice", "staff_reply"]


def customer_key(salt: str, ref: str) -> str:
    """The salted hash stored as the conversation (and consent) key.

    Outbox bodies carry this key as customer_ref on every channel, never the raw ref; the
    WhatsApp sender resolves it to the number in wa_contacts at send time.
    """
    return hashlib.sha256(f"{salt}:{ref}".encode()).hexdigest()


class InboundMessage(BaseModel):
    venue_id: UUID
    channel_id: UUID
    channel_kind: Literal["web", "whatsapp"]
    external_id: str
    customer_ref: str  # raw phone or web session id
    text: str
    cut: bool = False  # the text was cut at the channel's length limit: never a bare restart word
    received_at: datetime


class ItemRequest(BaseModel):
    ticket_code: str | None = None
    customer_group: str = "any"
    qty: int = Field(ge=1, le=50)


class BookingFields(BaseModel):
    visit_date: date | None = None
    session_time: time | None = None
    items: list[ItemRequest]


class Signal(BaseModel):
    intent: Intent
    lang: Lang
    fields: BookingFields


class QuoteLine(BaseModel):
    ticket_code: str
    customer_group: str
    qty: int
    unit_price: Decimal
    line_total: Decimal


class Quote(BaseModel):
    id: UUID
    venue_id: UUID
    conversation_id: UUID
    visit_date: date
    session_id: UUID | None
    lines: list[QuoteLine]
    total: Decimal
    currency: str
    expires_at: datetime


class ProposedAction(BaseModel):
    model_config = ConfigDict(frozen=True)  # an approved action must not change after the gate

    venue_id: UUID
    conversation_id: UUID
    kind: ActionKind
    text: str
    quote_id: UUID | None = None
    yes_message_id: UUID | None = None
    decision_key: str  # f"{message_id}:{n}": triggering inbound message id and action order


class OutboundMessage(BaseModel):
    conversation_id: UUID
    channel_kind: str
    customer_ref: str  # the conversation's customer_key
    text: str
    template_name: str | None = None
    template_vars: list[str] = []
    staff_user_id: UUID | None = None  # the panel user who wrote a staff_reply


class ChannelError(Exception):
    def __init__(self, message: str = "", retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class NoChannel(ChannelError):
    """This process has no sender for the message's channel: the row stays pending, uncounted."""


class ChannelPort(Protocol):
    async def send(self, msg: OutboundMessage) -> str:
        """Return the channel message id; raise ChannelError on failure."""
        ...


class StaffNotice(BaseModel):
    """An email to venue staff; the outbox body of a 'notify' row."""

    venue_id: UUID
    to: str
    subject: str
    body: str


class NotifyPort(Protocol):
    async def notify(self, notice: StaffNotice) -> None:
        """Raise ChannelError on failure."""
        ...
