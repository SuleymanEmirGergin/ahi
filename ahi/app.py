"""FastAPI service: the MCP endpoint, the owner webhook, the stage screen."""
import asyncio
import dataclasses
import hmac
import logging
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

from gishem.db import make_pool
from gishem.llm import LLM
from gishem.llm.backends import OpenAICompatBackend
from ahi import mcp_server, store, tools
from ahi.decide import QuoteRequest
from ahi.audit import audit
from ahi.channels import FakeOwnerChannel, OwnerChannel
from ahi.channels.dialog360 import Dialog360Channel
from ahi.channels.meta import MetaChannel
from ahi.channels.telegram import TelegramChannel
from ahi.customer import handle_customer
from ahi.owner import handle_owner
from ahi.settings import VSettings
from ahi.tts import VoiceReply, synthesize
from ahi.tools import Deps

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

IST = ZoneInfo("Europe/Istanbul")
settings = VSettings()


def build_channel(s: VSettings) -> OwnerChannel:
    if s.owner_channel == "telegram":
        return TelegramChannel(s.telegram_bot_token.get_secret_value(), s.owner_id)
    if s.owner_channel == "meta":
        return MetaChannel(s.meta_token.get_secret_value(), s.meta_phone_number_id, s.owner_id)
    if s.owner_channel == "dialog360":
        return Dialog360Channel(s.dialog360_api_key.get_secret_value(), s.owner_id)
    return FakeOwnerChannel()


async def build_deps(s: VSettings, pool) -> Deps:
    async with pool.connection() as c:
        row = await (await c.execute("select id from venues where slug = %s",
                                     (s.shop_slug,))).fetchone()
    if row is None:
        raise RuntimeError(f"no venue {s.shop_slug}: run python -m ahi.cli load data/shop.json")
    key = s.wiro_credentials() or "missing"
    return Deps(pool=pool, venue_id=row[0],
                llm=LLM(s, pool, OpenAICompatBackend(s.wiro_base_url, key)),
                owner_channel=build_channel(s), clock=lambda: datetime.now(IST))


mcp_app = mcp_server.mcp.streamable_http_app()


@asynccontextmanager
async def lifespan(app: FastAPI):
    pool = make_pool(settings.database_url)
    await pool.open()
    app.state.deps = await build_deps(settings, pool)
    mcp_server.configure(app.state.deps)
    async with mcp_server.mcp.session_manager.run():
        yield
    await pool.close()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health() -> dict:
    return {"ok": True}


_owner_lock = asyncio.Lock()  # one owner message at a time, in arrival order
log = logging.getLogger(__name__)


def _deps_for(msg) -> Deps:
    """A voice note gets its replies spoken too, when the channel can send audio."""
    deps = app.state.deps
    key = settings.wiro_credentials()
    if not (msg.audio_ref and settings.voice_reply and key
            and hasattr(deps.owner_channel, "send_audio")):
        return deps
    return dataclasses.replace(deps, owner_channel=VoiceReply(
        deps.owner_channel, lambda text: synthesize(text, key)))


async def _handle(msg) -> None:
    async with _owner_lock:
        try:
            await handle_owner(_deps_for(msg), msg)
        except Exception:
            log.exception("owner message failed")


@app.get("/hooks/owner/{token}")
async def owner_hook_verify(token: str, request: Request) -> PlainTextResponse:
    """Meta's one-time webhook check: echo hub.challenge when hub.verify_token is ours."""
    if not hmac.compare_digest(token.encode(), settings.owner_hook_token.encode()):
        raise HTTPException(404)
    q = request.query_params
    if q.get("hub.mode") != "subscribe" or not hmac.compare_digest(
            q.get("hub.verify_token", "").encode(), settings.owner_hook_token.encode()):
        raise HTTPException(403)
    return PlainTextResponse(q.get("hub.challenge", ""))


@app.post("/hooks/owner/{token}")
async def owner_hook(token: str, request: Request, background: BackgroundTasks) -> dict:
    if not hmac.compare_digest(token.encode(), settings.owner_hook_token.encode()):
        raise HTTPException(404)
    ch, payload = app.state.deps.owner_channel, await request.json()
    msg = ch.parse(payload)
    if msg:  # answer the webhook at once; a voice note takes seconds to transcribe
        background.add_task(_handle, msg)
    elif settings.customer_whatsapp and hasattr(ch, "parse_customer") and (
            cm := ch.parse_customer(payload)):
        background.add_task(_handle_customer, cm)
    return {"ok": True}


async def _handle_customer(msg) -> None:
    ch = app.state.deps.owner_channel
    try:
        await handle_customer(app.state.deps, lambda t: ch.send_to(msg.sender, t),
                              msg.sender, msg.text)
    except Exception:
        log.exception("customer message failed")


def summary(kind: str, p: dict) -> str:
    match kind:
        case "mandate":
            return f"Vekâlet sürüm {p['version']}"
        case "decision":
            items = ", ".join(f"{i['qty']} {i['name']}" for i in p["request"]["items"])
            pct = p["request"].get("discount_pct")
            ask = f"{items}" + (f", yüzde {pct} indirim" if pct else "")
            verdict = {"ok": "geçti", "needs_owner": "ustaya soruldu", "denied": "reddedildi"}
            tail = (f"{p['total']} TL" if p.get("total") else ""
                    if p["verdict"] == "needs_owner" else (p.get("reason") or p.get("rule") or ""))
            return f"Teklif: {ask} → {verdict[p['verdict']]} {tail}".strip()
        case "order":
            return f"Sipariş alındı: {p['total']} TL"
        case "owner_reply":  # status only: the owner's words can carry a customer's details
            return {"approved": "Usta onayladı", "denied": "Usta reddetti"}.get(p["status"], kind)
        case "text_gate":
            return f"Metin kapısı: {'geçti' if p['verdict'] == 'approved' else p['rule']}"
    return kind


_audit_memo: tuple[float, object] = (0.0, None)


async def _audit_cached(c):
    """The stage polls every second; one audit per second keeps it off the append lock."""
    global _audit_memo
    now = asyncio.get_running_loop().time()
    if now - _audit_memo[0] >= 1.0:
        _audit_memo = (now, await audit(c))
    return _audit_memo[1]


@app.get("/api/state")
async def state() -> dict:
    deps = app.state.deps
    async with deps.pool.connection() as c:
        m = await store.current_mandate(c, deps.venue_id)
        rows = await store.ledger_rows(c, 15)
        a = await _audit_cached(c)
        pending = await store.pending_requests(c, deps.venue_id)
        name = (await (await c.execute("select name from venues where id = %s",
                                       (deps.venue_id,))).fetchone())[0]
    return {"shop": name, "mandate": m.model_dump(mode="json"),
            "ledger": [{"id": r["id"], "kind": r["kind"], "summary": summary(r["kind"], r["payload"]),
                        "at": r["at"].astimezone(IST).strftime("%H:%M:%S")} for r in rows],
            "audit": {"ok": a.ok, "bad_row": a.bad_row, "reason": a.reason, "rows": a.rows},
            "pending": [{"kind": r.kind, "type": r.payload.get("type"), "pct": r.payload.get("pct")}
                        for r in pending]}


@app.get("/sahne")
async def sahne() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "sahne.html")


def _check_token(token: str) -> None:
    if not hmac.compare_digest(token.encode(), settings.mcp_path_token.encode()):
        raise HTTPException(404)


@app.get("/dene/{token}")
async def dene(token: str) -> FileResponse:
    _check_token(token)
    return FileResponse(Path(__file__).parent / "static" / "dene.html")


@app.post("/api/tools/{token}/{name}")
async def call_tool(token: str, name: str, request: Request) -> dict:
    """Web fallback: the same tool functions the MCP server wraps, called by buttons."""
    _check_token(token)
    deps = app.state.deps
    try:
        body = await request.json()
        match name:
            case "menu":
                return await tools.menu(deps)
            case "quote":
                return await tools.quote(deps, QuoteRequest(**body))
            case "place_order":
                return await tools.place_order(deps, str(body["quote_id"]),
                                               body["customer_confirmed"] is True, body.get("note"))
            case "order_status":
                return await tools.order_status(deps, str(body["order_id"]))
            case "ask_shop":
                return await tools.ask_shop(deps, str(body["question"]))
            case "wait_owner":
                return await tools.wait_owner(deps, str(body["request_id"]))
    except (KeyError, TypeError, ValueError) as e:  # pydantic's ValidationError is a ValueError
        raise HTTPException(422, str(e)) from e
    raise HTTPException(404)


# last: everything not matched above goes to the MCP app (its only route is /mcp/<token>)
app.mount("/", mcp_app)
