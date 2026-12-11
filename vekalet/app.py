"""FastAPI service: the MCP endpoint, the owner webhook, the stage screen."""
import asyncio
import hmac
import logging
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request

from gishem.db import make_pool
from gishem.llm import LLM
from gishem.llm.backends import OpenAICompatBackend
from vekalet import mcp_server
from vekalet.channels import FakeOwnerChannel, OwnerChannel
from vekalet.channels.dialog360 import Dialog360Channel
from vekalet.channels.telegram import TelegramChannel
from vekalet.owner import handle_owner
from vekalet.settings import VSettings
from vekalet.tools import Deps

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

IST = ZoneInfo("Europe/Istanbul")
settings = VSettings()


def build_channel(s: VSettings) -> OwnerChannel:
    if s.owner_channel == "telegram":
        return TelegramChannel(s.telegram_bot_token.get_secret_value(), s.owner_id)
    if s.owner_channel == "dialog360":
        return Dialog360Channel(s.dialog360_api_key.get_secret_value(), s.owner_id)
    return FakeOwnerChannel()


async def build_deps(s: VSettings, pool) -> Deps:
    async with pool.connection() as c:
        row = await (await c.execute("select id from venues where slug = %s",
                                     (s.shop_slug,))).fetchone()
    if row is None:
        raise RuntimeError(f"no venue {s.shop_slug}: run python -m vekalet.cli load data/shop.json")
    key = s.wiro_api_key.get_secret_value() if s.wiro_api_key else "missing"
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


async def _handle(msg) -> None:
    async with _owner_lock:
        try:
            await handle_owner(app.state.deps, msg)
        except Exception:
            log.exception("owner message failed")


@app.post("/hooks/owner/{token}")
async def owner_hook(token: str, request: Request, background: BackgroundTasks) -> dict:
    if not hmac.compare_digest(token, settings.owner_hook_token):
        raise HTTPException(404)
    msg = app.state.deps.owner_channel.parse(await request.json())
    if msg:  # answer the webhook at once; a voice note takes seconds to transcribe
        background.add_task(_handle, msg)
    return {"ok": True}


# last: everything not matched above goes to the MCP app (its only route is /mcp/<token>)
app.mount("/", mcp_app)
