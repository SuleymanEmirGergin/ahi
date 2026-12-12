"""Postgres reads and writes for the mandate, quotes, orders, owner requests and the kill switch."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from vekalet.decide import Decision, QuoteRequest
from vekalet.ledger import append
from vekalet.mandate import Mandate

QUOTE_TTL = timedelta(minutes=15)


@dataclass
class Quote:
    id: UUID
    venue_id: UUID
    mandate_version: int
    request: dict
    lines: list
    total: Decimal
    owner_pct: Decimal | None
    expires_at: datetime


@dataclass
class OwnerRequest:
    id: UUID
    venue_id: UUID
    kind: str
    payload: dict
    status: str
    answer: str | None


async def current_mandate(conn: AsyncConnection, venue_id: UUID) -> Mandate:
    row = await (await conn.execute(
        "select body from mandates where venue_id = %s order by version desc limit 1",
        (venue_id,))).fetchone()
    if row is None:
        raise LookupError(f"no mandate for venue {venue_id}")
    return Mandate(**row[0])


async def save_mandate(conn: AsyncConnection, venue_id: UUID, m: Mandate) -> None:
    body = m.model_dump(mode="json")
    await conn.execute("insert into mandates (venue_id, version, body) values (%s, %s, %s)",
                       (venue_id, m.version, Jsonb(body)))
    await append(conn, venue_id, "mandate", body)


async def is_killed(conn: AsyncConnection) -> bool:
    row = await (await conn.execute("select value from kv where key = 'kill'")).fetchone()
    return bool(row and row[0].get("on"))


async def set_kill(conn: AsyncConnection, on: bool) -> None:
    await conn.execute(
        "insert into kv (key, value) values ('kill', %s)"
        " on conflict (key) do update set value = excluded.value, updated_at = now()",
        (Jsonb({"on": on}),))


async def create_quote(conn: AsyncConnection, venue_id: UUID, m: Mandate, req: QuoteRequest,
                       d: Decision, owner_pct: Decimal | None, now: datetime) -> UUID:
    cur = await conn.execute(
        "insert into v_quotes (venue_id, mandate_version, request, lines, total, owner_pct,"
        " expires_at) values (%s, %s, %s, %s, %s, %s, %s) returning id",
        (venue_id, m.version, Jsonb(req.model_dump(mode="json")),
         Jsonb([ln.model_dump(mode="json") for ln in d.lines]), d.total, owner_pct,
         now + QUOTE_TTL))
    return (await cur.fetchone())[0]


async def get_quote(conn: AsyncConnection, quote_id: UUID) -> Quote | None:
    row = await (await conn.execute(
        "select id, venue_id, mandate_version, request, lines, total, owner_pct, expires_at"
        " from v_quotes where id = %s", (quote_id,))).fetchone()
    return Quote(*row) if row else None


async def create_order(conn: AsyncConnection, quote_id: UUID, note: str | None) -> tuple[UUID, bool]:
    cur = await conn.execute(
        "insert into v_orders (quote_id, note) values (%s, %s)"
        " on conflict (quote_id) do nothing returning id", (quote_id, note))
    row = await cur.fetchone()
    if row:
        return row[0], True
    row = await (await conn.execute("select id from v_orders where quote_id = %s",
                                    (quote_id,))).fetchone()
    return row[0], False


async def get_order(conn: AsyncConnection, order_id: UUID) -> tuple[str, UUID] | None:
    row = await (await conn.execute("select status, quote_id from v_orders where id = %s",
                                    (order_id,))).fetchone()
    return (row[0], row[1]) if row else None


async def create_request(conn: AsyncConnection, venue_id: UUID, kind: str, payload: dict) -> UUID:
    cur = await conn.execute(
        "insert into owner_requests (venue_id, kind, payload) values (%s, %s, %s) returning id",
        (venue_id, kind, Jsonb(payload)))
    return (await cur.fetchone())[0]


_REQ = "select id, venue_id, kind, payload, status, answer from owner_requests"


async def get_request(conn: AsyncConnection, rid: UUID) -> OwnerRequest | None:
    row = await (await conn.execute(_REQ + " where id = %s", (rid,))).fetchone()
    return OwnerRequest(*row) if row else None


async def pending_request(conn: AsyncConnection, venue_id: UUID,
                          kind: str | None = None) -> OwnerRequest | None:
    row = await (await conn.execute(
        _REQ + " where venue_id = %s and status = 'pending' and (%s::text is null or kind = %s)"
        " order by created_at, id limit 1", (venue_id, kind, kind))).fetchone()
    return OwnerRequest(*row) if row else None


async def resolve_request(conn: AsyncConnection, rid: UUID, status: str, answer: str | None) -> bool:
    """False when the request was already resolved: a late or second reply changes nothing."""
    cur = await conn.execute(
        "update owner_requests set status = %s, answer = %s, resolved_at = now()"
        " where id = %s and status = 'pending' returning id", (status, answer, rid))
    return await cur.fetchone() is not None


async def ledger_rows(conn: AsyncConnection, limit: int | None = None) -> list[dict]:
    """Newest first when limited, else the whole ledger oldest first."""
    q = "select id, kind, payload, created_at from ledger order by id"
    if limit:
        q = f"select * from ({q} desc limit {int(limit)}) t order by id desc"
    return [{"id": r[0], "kind": r[1], "payload": r[2], "at": r[3]}
            for r in await (await conn.execute(q)).fetchall()]


async def attach_quote(conn: AsyncConnection, rid: UUID, quote_id: UUID) -> bool:
    """Bind the first quote an approved request produced; False if one is bound already."""
    cur = await conn.execute(
        "update owner_requests set payload = payload || %s where id = %s"
        " and not payload ? 'quote_id'", (Jsonb({"quote_id": str(quote_id)}), rid))
    return cur.rowcount == 1


async def fresh_approvals(conn: AsyncConnection, venue_id: UUID,
                          minutes: int) -> list[OwnerRequest]:
    rows = await (await conn.execute(
        _REQ + " where venue_id = %s and kind = 'approval' and status = 'pending'"
        " and created_at > now() - make_interval(mins => %s) order by created_at, id",
        (venue_id, minutes))).fetchall()
    return [OwnerRequest(*r) for r in rows]


async def pending_requests(conn: AsyncConnection, venue_id: UUID) -> list[OwnerRequest]:
    rows = await (await conn.execute(
        _REQ + " where venue_id = %s and status = 'pending' order by created_at, id",
        (venue_id,))).fetchall()
    return [OwnerRequest(*r) for r in rows]
