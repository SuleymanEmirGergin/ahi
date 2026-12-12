"""The quote decision: pure and deterministic, so the auditor can rerun it from the ledger."""
from datetime import datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, Field

from ahi.mandate import Hours, Mandate, find_item


class OrderLine(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    qty: int = Field(ge=1, le=50)


class QuoteRequest(BaseModel):
    items: list[OrderLine] = Field(min_length=1, max_length=20)
    discount_pct: Decimal | None = Field(default=None, ge=0, le=100)


class PricedLine(BaseModel):
    name: str
    qty: int
    unit_price: Decimal
    line_total: Decimal


class Decision(BaseModel):
    verdict: Literal["ok", "needs_owner", "denied"]
    rule: str | None
    reason: str | None
    lines: list[PricedLine]
    total: Decimal | None


def open_for_delivery(h: Hours, t: time) -> bool:
    if h.delivery_until < h.open:  # the shop delivers past midnight
        return t >= h.open or t < h.delivery_until
    return h.open <= t < h.delivery_until


def _no(rule: str, reason: str, lines: list[PricedLine] | None = None) -> Decision:
    return Decision(verdict="denied", rule=rule, reason=reason, lines=lines or [], total=None)


def decide_quote(m: Mandate, req: QuoteRequest, now: datetime,
                 owner_pct: Decimal | None = None) -> Decision:
    if not open_for_delivery(m.hours, now.time()):
        return _no("HOURS", f"paket servis {m.hours.open:%H:%M}-{m.hours.delivery_until:%H:%M} arası")
    lines = []
    bulk_qty = 0
    for r in req.items:
        item = find_item(m, r.name)
        if item is None:
            return _no("MENU", f"'{r.name}' menüde yok. Menü: " + ", ".join(i.name for i in m.items))
        if item.stock == "bitti":
            return _no("STOCK", f"{item.name} bitti")
        bulk_qty += r.qty if item.counts_for_discount else 0
        lines.append(PricedLine(name=item.name, qty=r.qty, unit_price=item.price,
                                line_total=item.price * r.qty))
    subtotal = sum((ln.line_total for ln in lines), Decimal(0))
    pct = req.discount_pct or Decimal(0)
    if pct:
        allowed = max((d.max_pct for d in m.discounts if bulk_qty >= d.min_qty), default=Decimal(0))
        if owner_pct is not None:
            allowed = max(allowed, owner_pct)
        if pct > allowed:
            return Decision(verdict="needs_owner", rule="DISCOUNT",
                            reason=f"yüzde {pct.normalize():f} indirim vekâlette yok",
                            lines=lines, total=None)
    total = (subtotal * (100 - pct) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return Decision(verdict="ok", rule=None, reason=None, lines=lines, total=total)
