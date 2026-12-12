"""Append-only, hash-chained ledger of mandates, decisions, owner replies and orders.

Same design as gishem's safety/gatelog.py, but each row keeps the inputs of its decision and
the mandate version, so vekalet.audit can rerun the decision without the model.
"""
import hashlib
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.types.json import Jsonb

from gishem.db import canonical_json
from vekalet.decide import QuoteRequest, decide_quote
from vekalet.mandate import Mandate

LOCK_KEY = 0x6C656467  # "ledg": serializes appends and audits across connections
HEAD_KEY = "ledger_head"


def row_hash(prev_hash: str, kind: str, payload: dict) -> str:
    return hashlib.sha256((prev_hash + canonical_json({"kind": kind, "payload": payload})).encode()
                          ).hexdigest()


async def head(conn: AsyncConnection) -> str:
    row = await (await conn.execute("select value->>'hash' from kv where key = %s",
                                    (HEAD_KEY,))).fetchone()
    return row[0] if row else ""


async def append(conn: AsyncConnection, venue_id: UUID, kind: str, payload: dict) -> int:
    async with conn.transaction():
        await conn.execute("select pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        # chain from the kv head, not the last row: a deleted tail stays detectable after appends
        prev = await head(conn)
        h = row_hash(prev, kind, payload)
        cur = await conn.execute(
            "insert into ledger (venue_id, kind, payload, prev_hash, hash)"
            " values (%s, %s, %s, %s, %s) returning id",
            (venue_id, kind, Jsonb(payload), prev, h))
        rid = (await cur.fetchone())[0]
        await conn.execute(
            "insert into kv (key, value) values (%s, %s)"
            " on conflict (key) do update set value = excluded.value, updated_at = now()",
            (HEAD_KEY, Jsonb({"hash": h})))
    return rid


def _s(d: Decimal | None) -> str | None:
    return None if d is None else str(d)


def decision_payload(m: Mandate, req: QuoteRequest, now: datetime,
                     owner_pct: Decimal | None = None, quote_id: UUID | None = None) -> dict:
    d = decide_quote(m, req, now, owner_pct)
    return {"mandate_version": m.version, "request": req.model_dump(mode="json"),
            "now": now.isoformat(), "owner_pct": _s(owner_pct), "verdict": d.verdict,
            "rule": d.rule, "total": _s(d.total), "quote_id": None if quote_id is None else str(quote_id)}
