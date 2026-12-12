"""Customers who write to the shop's own WhatsApp number.

Same tools, mandate and ledger as the Claude connector. The model only reads the message into
items, a discount and a question; the code prices it, asks the owner, and only a plain "evet"
from the customer places the order.
"""
import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from ahi import store, tools
from ahi.decide import OrderLine, QuoteRequest
from ahi.owner import _answer
from ahi.tools import Deps
from gishem.llm import Abstain, BudgetExceeded

log = logging.getLogger(__name__)
Send = Callable[[str], Awaitable[None]]
WAIT_S = 600  # the owner's yes is fresh for 10 minutes (owner.FRESH_MIN), so wait no longer
NOT_UNDERSTOOD = ("Anlayamadım. Ne istediğini menüdeki adıyla ve adetle yazar mısın? "
                  "Örnek: 2 tam zurna dürüm. Menü için 'menü' yaz.")

READ = """You read one WhatsApp message a customer sent to a Turkish restaurant.
Return what they want, never a reply:
- kind=order: items with the exact menu names below and quantities, and discount_pct if they
  ask for a discount ("yüzde 20 indirim" is 20). Never invent a discount or an item.
- kind=menu: they ask what there is or what it costs.
- kind=question: any other question for the shop, copied in question.
- kind=other: greetings or anything else.
Menu names:
"""


class Line(BaseModel):
    name: str
    qty: int = Field(ge=1, le=500)


class CustomerIntent(BaseModel):
    kind: Literal["order", "menu", "question", "other"]
    items: list[Line] = []
    discount_pct: Decimal | None = None
    question: str | None = None


@dataclass
class Chat:
    quote: dict | None = None  # the priced offer waiting for this customer's yes
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


# shortcut: in memory, a restart forgets open offers; move to the db if customers wait across deploys
_chats: dict[str, Chat] = {}
_tasks: set[asyncio.Task] = set()


def _items(lines) -> str:
    return ", ".join(f"{ln['qty']} {ln['name']}" for ln in lines)


def _offer(q: dict, pct: Decimal | None = None) -> str:
    # the quote dict has no discount field, so the caller passes the requested pct
    disc = f", yüzde {pct.normalize():f} indirimle" if pct else ""
    return (f"{_items(q['lines'])}{disc}: toplam {q['total']} TL. "
            "Onaylıyor musun? Evet ya da hayır yaz.")


async def _read(deps: Deps, text: str) -> CustomerIntent | None:
    async with deps.pool.connection() as conn:
        m = await store.current_mandate(conn, deps.venue_id)
    system = READ + json.dumps([i.name for i in m.items], ensure_ascii=False)
    try:
        return await deps.llm.parse("customer_read", "small", system, text, CustomerIntent,
                                    deps.venue_id, max_out=512)
    except (Abstain, BudgetExceeded):
        return None


async def _menu_text(deps: Deps) -> str:
    m = await tools.menu(deps)
    if m.get("status") == "closed":
        return m["message"]
    items = "\n".join(f"{i['name']}: {i['price']} TL" for i in m["items"] if i["stock"] != "bitti")
    h = m["hours"]
    return f"Menü:\n{items}\nPaket servis {h['delivery_until']}'a kadar."


async def _price(deps: Deps, chat: Chat, send: Send, req: QuoteRequest) -> None:
    q = await tools.quote(deps, req)
    if q.get("status") == "closed":
        await send(q["message"])
    elif q["verdict"] == "ok":
        chat.quote = q
        await send(_offer(q, req.discount_pct))
    elif q["verdict"] == "needs_owner" and q.get("request_id"):
        await send(f"Yüzde {req.discount_pct.normalize():f} indirim vekâlette yok. "
                   "Ustaya soruyorum, cevap gelince yazarım.")
        _spawn(_await_discount(deps, chat, send, req, q["request_id"]))
    else:
        await send(q.get("reason") or "Bu siparişi şu an alamıyorum.")


async def _wait(deps: Deps, request_id: str) -> dict:
    loop = asyncio.get_running_loop()
    end = loop.time() + WAIT_S
    while True:
        r = await tools.wait_owner(deps, request_id, timeout_s=min(45, max(1, end - loop.time())))
        if r["status"] != "pending" or loop.time() >= end:
            return r


async def _await_discount(deps: Deps, chat: Chat, send: Send, req: QuoteRequest, rid: str) -> None:
    r = await _wait(deps, rid)
    async with chat.lock:
        if r["status"] == "approved" and r.get("quote", {}).get("quote_id"):
            chat.quote = r["quote"]
            await send("Usta onayladı. " + _offer(r["quote"], req.discount_pct))
            return
        await send("Usta bu indirimi onaylamadı." if r["status"] == "denied"
                   else "Usta şu an cevap veremedi.")
        await _price(deps, chat, send, req.model_copy(update={"discount_pct": None}))


async def _await_answer(deps: Deps, send: Send, rid: str) -> None:
    r = await _wait(deps, rid)
    await send(f"Ustanın cevabı: {r['answer']}" if r.get("answer")
               else "Usta şu an cevap veremedi. Dükkânı arayabilirsin.")


def _spawn(coro) -> None:
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


async def handle_customer(deps: Deps, send: Send, sender: str, text: str | None) -> None:
    if not text or not text.strip():
        await send("Şimdilik yazıyla sipariş alıyorum. Ne istediğini yazar mısın?")
        return
    chat = _chats.setdefault(sender, Chat())
    async with chat.lock:
        ans = _answer(text)
        if ans and chat.quote:  # the customer's consent is read by code, never by the model
            q, chat.quote = chat.quote, None
            if ans == "no":
                await send("Tamam, siparişi iptal ettim.")
                return
            o = await tools.place_order(deps, q["quote_id"], customer_confirmed=True,
                                        note=f"WhatsApp müşterisi +{sender}")
            if o.get("order_id"):
                await send(f"Siparişin alındı. Toplam {o['total']} TL. Usta hazırlamaya başlıyor."
                           + (f" {o['message']}" if o.get("message") else ""))
            else:
                await send(o.get("message") or "Sipariş alınamadı.")
            return
        if ans:
            await send("Bekleyen bir teklif yok. Ne istediğini yazar mısın?")
            return
        intent = await _read(deps, text)
        if intent is None or intent.kind == "other" or (intent.kind == "order" and not intent.items):
            await send(NOT_UNDERSTOOD)
        elif intent.kind == "menu":
            await send(await _menu_text(deps))
        elif intent.kind == "question":
            a = await tools.ask_shop(deps, intent.question or text)
            if a["status"] == "answered":
                await send(a["answer"])
            elif a["status"] == "asked_owner":
                await send("Bunu ustaya soruyorum, cevap gelince yazarım.")
                _spawn(_await_answer(deps, send, a["request_id"]))
            else:
                await send(a.get("message") or "Şu an cevap veremiyorum.")
        else:
            try:
                req = QuoteRequest(items=[OrderLine(name=i.name, qty=i.qty) for i in intent.items],
                                   discount_pct=intent.discount_pct or None)
            except ValidationError:
                await send(NOT_UNDERSTOOD)
                return
            await _price(deps, chat, send, req)
