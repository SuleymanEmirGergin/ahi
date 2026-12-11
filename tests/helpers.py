"""Shared test data: one sample shop mandate and small builders."""
from datetime import datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from vekalet.decide import OrderLine, QuoteRequest
from vekalet.mandate import Discount, HealthClaim, Hours, Item, Mandate

IST = ZoneInfo("Europe/Istanbul")


def sample_mandate() -> Mandate:
    return Mandate(
        version=1,
        items=[
            Item(name="tavuk döner dürüm", price=Decimal(180)),
            Item(name="et döner dürüm", price=Decimal(240), stock="az"),
            Item(name="kuru fasulye", price=Decimal(150), stock="bitti"),
            Item(name="mercimek çorbası", price=Decimal(90)),
        ],
        discounts=[Discount(min_qty=10, max_pct=Decimal(10))],
        hours=Hours(open=time(11), close=time(23), delivery_until=time(22)),
        promises=["Teslim en fazla 40 dakika sürer."],
        remedies=["Geç kalan siparişe ayran ikram edilir."],
        health=[HealthClaim(item="mercimek çorbası", claim="vejetaryen")],
    )


def req(*items: tuple[str, int], pct: int | None = None) -> QuoteRequest:
    return QuoteRequest(items=[OrderLine(name=n, qty=q) for n, q in items],
                        discount_pct=None if pct is None else Decimal(pct))


def at(hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, 12, h, m, tzinfo=IST)


async def seed_mandate(conn, venue, m: Mandate) -> int:
    from vekalet.ledger import append
    return await append(conn, venue, "mandate", m.model_dump(mode="json"))
