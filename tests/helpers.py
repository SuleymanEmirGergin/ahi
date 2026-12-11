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


async def bump_price(deps, name: str, price: Decimal) -> None:
    from vekalet.mandate import MandateChange, apply_change
    from vekalet.store import current_mandate, save_mandate
    async with deps.pool.connection() as c:
        m = await current_mandate(c, deps.venue_id)
        await save_mandate(c, deps.venue_id,
                           apply_change(m, [MandateChange(op="set_price", item=name, price=price)]))


async def ledger_kinds(deps) -> list[str]:
    async with deps.pool.connection() as c:
        return [r[0] for r in await (await c.execute("select kind from ledger order by id")).fetchall()]


async def set_kill_flag(deps, on: bool) -> None:
    from vekalet.store import set_kill
    async with deps.pool.connection() as c:
        await set_kill(c, on)


def txt(text: str):
    from vekalet.channels import OwnerInbound
    return OwnerInbound("111", text, None)


def voice(ref: str):
    from vekalet.channels import OwnerInbound
    return OwnerInbound("111", None, ref)


def fake_transcribe(result: str):
    async def _t(audio: bytes, mime: str) -> str:
        return result
    return _t


async def is_killed_flag(deps) -> bool:
    from vekalet.store import is_killed
    async with deps.pool.connection() as c:
        return await is_killed(c)


async def owner_reply_count(deps) -> int:
    async with deps.pool.connection() as c:
        row = await (await c.execute("select count(*) from ledger where kind = 'owner_reply'")).fetchone()
        return row[0]


async def current_version(deps) -> int:
    from vekalet.store import current_mandate
    async with deps.pool.connection() as c:
        return (await current_mandate(c, deps.venue_id)).version
