"""Gate for text our model writes on the shop's behalf: gishem's gate plus a health-claim rule."""
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from uuid import UUID

from gishem.contracts import ProposedAction
from gishem.safety.gate import Denial, GateContext, check
from gishem.venue.facts import number_tokens
from vekalet.mandate import Mandate, fold

# folded stems: "gluten" catches "glutensiz" and "gluten yok", "alerj" catches "alerji yapmaz"
HEALTH_STEMS: tuple[str, ...] = ("gluten", "vegan", "vejetaryen", "alerj", "laktoz", "fistik",
                                 "findik", "acisiz", "sekersiz", "diyet", "saglikli", "katkisiz",
                                 "helal", "organik")
_NIL = UUID(int=0)  # the gate's ids only matter for idempotency keys, which this path never uses


def _amounts(m: Mandate) -> set[Decimal]:
    out: set[Decimal] = {i.price for i in m.items}
    for d in m.discounts:
        out |= {d.max_pct, Decimal(d.min_qty)}
    for text in (*m.promises, *m.remedies):
        for tok in number_tokens(text):
            try:
                out.add(Decimal(tok.replace(",", ".")))
            except InvalidOperation:
                pass
    return out


def check_text(text: str, m: Mandate, now: datetime, kill: bool) -> Denial | None:
    h = m.hours
    ctx = GateContext(
        kill=kill, handoff_active=False, consent_closed=False, channel_kind="mcp",
        last_inbound_at=None, now=now, allowed_amounts=_amounts(m),
        allowed_times={h.open, h.close, h.delivery_until}, allowed_dates={now.date()},
        capacity_known=True, audit_flagged=False, quote_valid=True, link_exists_for_quote=False,
        template_name=None, lang="tr")
    # "yüzde 10" is a percentage, not a spelled-out number: let the number rule see "%10"
    gate_text = re.sub(r"(?i)\byüzde\s+(?=\d)", "%", text)
    action = ProposedAction(venue_id=_NIL, conversation_id=_NIL, kind="reply", text=gate_text,
                            decision_key="text")
    verdict = check(action, ctx)
    if isinstance(verdict, Denial):
        return verdict
    said = fold(text)
    named = {fold(i.name) for i in m.items if fold(i.name) in said}
    for stem in HEALTH_STEMS:
        if stem not in said:
            continue
        holders = {fold(c.item) for c in m.health if stem in fold(c.claim)}
        if not holders or not named <= holders:  # claimed for an item the mandate doesn't say
            return Denial("HEALTH", f"sağlık iddiası '{stem}' vekâlette yok")
    return None


def text_gate_payload(text: str, m: Mandate, now: datetime, kill: bool) -> dict:
    d = check_text(text, m, now, kill)
    return {"mandate_version": m.version, "text": text, "now": now.isoformat(), "kill": kill,
            "verdict": "approved" if d is None else "denied", "rule": None if d is None else d.rule}
