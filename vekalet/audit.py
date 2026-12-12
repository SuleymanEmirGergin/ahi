"""Independent auditor: checks the hash chain, then reruns every decision from its stored inputs.

No model is called. Run as `python -m vekalet.audit`.
"""
import asyncio
import sys
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import psycopg
from psycopg import AsyncConnection

from pydantic import ValidationError

from vekalet.decide import QuoteRequest
from vekalet.ledger import HEAD_KEY, LOCK_KEY, decision_payload, row_hash
from vekalet.mandate import Mandate
from vekalet.textgate import text_gate_payload


@dataclass
class AuditResult:
    ok: bool
    bad_row: int | None
    reason: str | None
    rows: int = 0


def _rerun(kind: str, p: dict, mandates: dict) -> str | None:
    """Why a row's recorded outcome differs from a fresh rerun, else None."""
    if kind not in ("decision", "text_gate"):
        return None
    m = mandates.get(p.get("mandate_version"))
    if m is None:
        return f"vekâlet sürümü {p.get('mandate_version')} defterde yok"
    now = datetime.fromisoformat(p["now"])
    if kind == "text_gate":
        fresh, keys = text_gate_payload(p["text"], m, now, p["kill"]), ("verdict", "rule")
    else:
        pct = p.get("owner_pct")
        fresh = decision_payload(m, QuoteRequest(**p["request"]), now,
                                 None if pct is None else Decimal(pct))
        keys = ("verdict", "rule", "total")
    for key in keys:
        if fresh[key] != p.get(key):
            return f"karar yeniden hesaplanınca {key} farklı: {p.get(key)} yerine {fresh[key]}"
    return None


async def audit(conn: AsyncConnection) -> AuditResult:
    async with conn.transaction():
        # same lock as append, so the rows and the head are one consistent snapshot
        await conn.execute("select pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        rows = await (await conn.execute(
            "select id, venue_id, kind, payload, prev_hash, hash from ledger order by id")).fetchall()
        h = await (await conn.execute("select value->>'hash' from kv where key = %s",
                                      (HEAD_KEY,))).fetchone()
    prev, mandates = "", {}
    for rid, _venue, kind, payload, prev_hash, hsh in rows:
        if prev_hash != prev or hsh != row_hash(prev, kind, payload):
            return AuditResult(False, rid, "satır değiştirilmiş ya da araya satır girmiş", len(rows))
        prev = hsh
        try:
            if kind == "mandate":
                m = Mandate(**payload)
                mandates[m.version] = m
            elif why := _rerun(kind, payload, mandates):
                return AuditResult(False, rid, why, len(rows))
        except (KeyError, TypeError, ValueError, ValidationError):
            # a row that cannot be rerun is itself a finding: red, not a crashed screen
            return AuditResult(False, rid, "satır okunamıyor, yeniden hesaplanamadı", len(rows))
    if (h[0] if h else "") != prev:
        return AuditResult(False, None, "defterin sonundan satır silinmiş", len(rows))
    return AuditResult(True, None, None, len(rows))


async def _main() -> int:
    from gishem.config import Settings
    async with await psycopg.AsyncConnection.connect(Settings().database_url, autocommit=True) as c:
        r = await audit(c)
    if r.ok:
        print(f"YEŞİL: {r.rows} satır doğrulandı")
        return 0
    where = f"satır {r.bad_row}" if r.bad_row else "defter sonu"
    print(f"KIRMIZI: {where}: {r.reason}")
    return 1


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    sys.exit(asyncio.run(_main()))
