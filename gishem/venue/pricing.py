from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from gishem.contracts import ItemRequest, QuoteLine


class PriceRule(BaseModel):
    # Ids are None for rules that never touched the database (price fixtures).
    id: UUID | None = None
    venue_id: UUID | None = None
    ticket_type_id: UUID | None = None
    ticket_code: str
    day_type: Literal["any", "weekday", "weekend"] = "any"
    customer_group: str = "any"
    channel: Literal["any", "online", "box_office"] = "any"
    min_group_size: int = 1
    combo_code: str | None = None
    price: Decimal
    currency: str = "TRY"
    valid_from: date
    valid_to: date | None = None


class NoPrice(Exception):
    def __init__(self, ticket_code: str | None, customer_group: str):
        super().__init__(f"no price for {ticket_code}/{customer_group}")
        self.ticket_code = ticket_code
        self.customer_group = customer_group


class AmbiguousPrice(Exception):
    def __init__(self, rule_ids: list[UUID | None]):
        super().__init__(f"equally specific rules disagree: {rule_ids}")
        self.rule_ids = rule_ids


class MixedCurrency(Exception):
    def __init__(self, currencies: list[str]):
        super().__init__(f"winning rules mix currencies: {currencies}")
        self.currencies = currencies


def day_type(d: date) -> str:
    return "weekend" if d.weekday() >= 5 else "weekday"


def in_force(r: PriceRule, d: date) -> bool:
    return r.valid_from <= d and (r.valid_to is None or d <= r.valid_to)


def valid_on(r: PriceRule, d: date) -> bool:
    return in_force(r, d) and r.day_type in ("any", day_type(d))


def specificity(r: PriceRule) -> int:
    return sum(
        [
            r.day_type != "any",
            r.customer_group != "any",
            r.channel != "any",
            r.min_group_size > 1,
            r.combo_code is not None,
        ]
    )


def match_rules(
    rules: list[PriceRule],
    visit_date: date,
    items: list[ItemRequest],
    channel: str = "online",
    combo_code: str | None = None,
) -> list[PriceRule]:
    """The winning rule for each item, in item order."""
    people = sum(i.qty for i in items)
    winners = []
    for item in items:
        cands = [
            r
            for r in rules
            if r.ticket_code == item.ticket_code
            and valid_on(r, visit_date)
            and r.customer_group in ("any", item.customer_group)
            and r.channel in ("any", channel)
            and r.min_group_size <= people
            and r.combo_code in (None, combo_code)
        ]
        if not cands:
            raise NoPrice(item.ticket_code, item.customer_group)
        best = max(map(specificity, cands))
        top = [r for r in cands if specificity(r) == best]
        if len({(r.price, r.currency) for r in top}) > 1:
            raise AmbiguousPrice([r.id for r in top])
        winners.append(top[0])
    currencies = sorted({r.currency for r in winners})
    if len(currencies) > 1:
        raise MixedCurrency(currencies)
    return winners


def price_lines(
    rules: list[PriceRule],
    visit_date: date,
    items: list[ItemRequest],
    channel: str = "online",
    combo_code: str | None = None,
) -> list[QuoteLine]:
    winners = match_rules(rules, visit_date, items, channel, combo_code)
    return [
        QuoteLine(
            ticket_code=item.ticket_code,
            customer_group=item.customer_group,
            qty=item.qty,
            unit_price=r.price,
            line_total=r.price * item.qty,
        )
        for item, r in zip(items, winners)
    ]
