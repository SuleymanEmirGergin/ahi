"""The tools the customer's assistant calls. Plain async functions; mcp_server.py wraps them.

Every return value is JSON-ready: Decimal and UUID come back as strings.
"""
import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from psycopg_pool import AsyncConnectionPool

from gishem.llm import LLM
from vekalet import store
from vekalet.channels import OwnerChannel
from vekalet.decide import Decision, QuoteRequest, decide_quote, open_for_delivery
from vekalet.ledger import append, decision_payload
from vekalet.roles import answer_question
from vekalet.textgate import text_gate_payload

log = logging.getLogger(__name__)
QUESTION_MAX, NOTE_MAX = 500, 200
UNREACHABLE = "Dükkân sahibine şu an ulaşılamıyor."
CLOSED = {"status": "closed", "rule": "KILL", "message": "Dükkân şu an sipariş almıyor."}


@dataclass
class Deps:
    pool: AsyncConnectionPool
    venue_id: UUID
    llm: LLM
    owner_channel: OwnerChannel
    clock: Callable[[], datetime]


async def _notify(deps: "Deps", text: str) -> bool:
    try:
        await deps.owner_channel.send(text)
        return True
    except Exception:
        log.exception("owner message could not be sent")
        return False


def _items(lines) -> str:
    return ", ".join(f"{ln['qty']} {ln['name']}" for ln in lines)


def _decision(d: Decision) -> dict:
    return {"verdict": d.verdict, "rule": d.rule, "reason": d.reason,
            "lines": [ln.model_dump(mode="json") for ln in d.lines],
            "total": None if d.total is None else str(d.total)}


async def _decide(deps: Deps, conn, req: QuoteRequest, owner_pct: Decimal | None) -> dict:
    """Decide, write the decision to the ledger, and keep a quote when the answer is ok."""
    m, now = await store.current_mandate(conn, deps.venue_id), deps.clock()
    d = decide_quote(m, req, now, owner_pct)
    out = _decision(d)
    qid = None
    if d.verdict == "ok":
        qid = await store.create_quote(conn, deps.venue_id, m, req, d, owner_pct, now)
        out["quote_id"] = str(qid)
    await append(conn, deps.venue_id, "decision",
                 decision_payload(m, req, now, owner_pct, qid))
    return out


async def menu(deps: Deps) -> dict:
    async with deps.pool.connection() as conn:
        if await store.is_killed(conn):
            return CLOSED
        m = await store.current_mandate(conn, deps.venue_id)
    h = m.hours
    return {"status": "open" if open_for_delivery(h, deps.clock().time()) else "closed_hours",
            "items": [{"name": i.name, "price": str(i.price), "stock": i.stock} for i in m.items],
            "hours": {"open": f"{h.open:%H:%M}", "close": f"{h.close:%H:%M}",
                      "delivery_until": f"{h.delivery_until:%H:%M}"},
            "health": [{"item": c.item, "claim": c.claim} for c in m.health],
            "open_now": open_for_delivery(h, deps.clock().time())}


async def quote(deps: Deps, req: QuoteRequest) -> dict:
    async with deps.pool.connection() as conn:
        if await store.is_killed(conn):
            return CLOSED
        out = await _decide(deps, conn, req, None)
        if out["verdict"] == "needs_owner":
            pct = f"{req.discount_pct.normalize():f}"
            rid = await store.create_request(conn, deps.venue_id, "approval", {
                "type": "discount", "request": req.model_dump(mode="json"), "pct": pct})
            if await _notify(deps, f"Müşteri {_items(out['lines'])} için yüzde {pct} indirim "
                                    "istiyor. Vekâlette yok. Olur mu?"):
                out["request_id"] = str(rid)
            else:  # a request the owner never saw must not wait for, or catch, his next message
                await store.resolve_request(conn, rid, "denied", None)
                out.update(verdict="denied", rule="OWNER_UNREACHABLE", reason=UNREACHABLE)
    return out


def _uuid(v) -> UUID | None:
    try:
        return v if isinstance(v, UUID) else UUID(str(v))
    except ValueError:
        return None


async def place_order(deps: Deps, quote_id, customer_confirmed: bool, note: str | None) -> dict:
    async with deps.pool.connection() as conn:
        if await store.is_killed(conn):
            return CLOSED
        if note and len(note) > NOTE_MAX:
            return {"status": "denied", "rule": "TOO_LONG",
                    "message": f"Not en fazla {NOTE_MAX} karakter olabilir."}
        if not customer_confirmed:
            return {"status": "denied", "rule": "CONSENT",
                    "message": "Müşteri açıkça onaylamadan sipariş verilmez."}
        qid = _uuid(quote_id)
        q = await store.get_quote(conn, qid) if qid else None
        m = await store.current_mandate(conn, deps.venue_id)
        if q is None or q.expires_at <= deps.clock() or q.mandate_version != m.version:
            return {"status": "denied", "rule": "QUOTE",
                    "message": "Teklif geçersiz ya da süresi dolmuş. Yeniden teklif al."}
        oid, new = await store.create_order(conn, q.id, note)
        out = {"status": "alindi", "order_id": str(oid), "total": str(q.total)}
        if new:
            await append(conn, deps.venue_id, "order",
                         {"quote_id": str(q.id), "order_id": str(oid), "total": str(q.total)})
            text = f"Yeni sipariş: {_items(q.lines)}. Toplam {q.total} TL."
            # shortcut: a failed notice is not retried, the order shows on the stage screen
            if not await _notify(deps, text + (f" Not: {note}" if note else "")):
                out.update(owner_notified=False, message="Sipariş kaydedildi ama dükkâna haber "
                           "gidemedi. Dükkânı telefonla arayıp teyit edin.")
    return out


async def order_status(deps: Deps, order_id) -> dict:
    oid = _uuid(order_id)
    async with deps.pool.connection() as conn:
        row = await store.get_order(conn, oid) if oid else None
    if row is None:
        return {"status": "unknown", "message": "Böyle bir sipariş yok."}
    return {"status": row[0], "order_id": str(oid)}


async def ask_shop(deps: Deps, question: str) -> dict:
    if not question.strip() or len(question) > QUESTION_MAX:
        return {"status": "denied", "rule": "TOO_LONG",
                "message": f"Soru 1 ile {QUESTION_MAX} karakter arası olmalı."}
    async with deps.pool.connection() as conn:
        if await store.is_killed(conn):
            return CLOSED
        m, now = await store.current_mandate(conn, deps.venue_id), deps.clock()
        a = await answer_question(deps.llm, deps.venue_id, question, m)
        if a.answer and not a.out_of_mandate:
            gate = text_gate_payload(a.answer, m, now, kill=False)
            await append(conn, deps.venue_id, "text_gate", gate)
            if gate["verdict"] == "approved":
                return {"status": "answered", "answer": a.answer}
        rid = await store.create_request(conn, deps.venue_id, "approval",
                                         {"type": "question", "question": question})
        if not await _notify(deps, f"Müşteri soruyor: {question}"):
            await store.resolve_request(conn, rid, "denied", None)
            return {"status": "denied", "rule": "OWNER_UNREACHABLE", "message": UNREACHABLE}
    return {"status": "asked_owner", "request_id": str(rid)}


async def wait_owner(deps: Deps, request_id, timeout_s: float = 45) -> dict:
    rid = _uuid(request_id)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while True:
        async with deps.pool.connection() as conn:
            r = await store.get_request(conn, rid) if rid else None
            if r is None:
                return {"status": "unknown"}
            if r.status != "pending" or loop.time() >= deadline:
                break
        await asyncio.sleep(1)
    out = {"status": r.status}
    if r.payload.get("type") == "question":
        out["answer"] = r.answer
    elif r.status == "approved":
        async with deps.pool.connection() as conn:
            out["quote"] = await _approved_quote(deps, conn, r)
    return out


def _quote_out(q: store.Quote) -> dict:
    return {"verdict": "ok", "rule": None, "reason": None, "lines": q.lines,
            "total": str(q.total), "quote_id": str(q.id)}


async def _approved_quote(deps: Deps, conn, r: store.OwnerRequest) -> dict:
    """One owner yes is one quote: later calls get the same one back, not a new discount."""
    if bound := r.payload.get("quote_id"):
        return _quote_out(await store.get_quote(conn, UUID(bound)))
    fresh = await _decide(deps, conn, QuoteRequest(**r.payload["request"]), Decimal(r.payload["pct"]))
    if fresh.get("quote_id") and not await store.attach_quote(conn, r.id, UUID(fresh["quote_id"])):
        r = await store.get_request(conn, r.id)  # a parallel call bound its quote first
        return _quote_out(await store.get_quote(conn, UUID(r.payload["quote_id"])))
    return fresh
