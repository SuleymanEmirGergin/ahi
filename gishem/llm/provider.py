"""The single door to an LLM: redaction, a per-venue monthly budget and cost logging."""
import logging
import time
from typing import Literal, TypeVar
from uuid import UUID

from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from gishem.config import Settings
from gishem.db import xact_lock
from gishem.llm.backends import Abstain, Backend, BackendResult, BudgetExceeded
from gishem.llm.redact import redact

T = TypeVar("T", bound=BaseModel)
log = logging.getLogger(__name__)

# Spend in the venue's current calendar month (in its own timezone) and its cap.
_SPENT = """
select coalesce((select sum(cost_usd) from llm_calls c
                 where c.venue_id = v.id
                   and c.created_at >= date_trunc('month', now(), v.timezone)), 0),
       coalesce(v.llm_cap_usd, %s)
from venues v where v.id = %s
"""


class LLM:
    def __init__(self, settings: Settings, pool: AsyncConnectionPool, backend: Backend,
                 small_backend: Backend | None = None):
        # `backend` serves the mid tier (and the small one unless `small_backend` is given)
        self.s, self.pool, self.backend = settings, pool, backend
        self.small_backend = small_backend or backend

    async def parse(self, role: str, tier: Literal["small", "mid"], system_prefix: str,
                    user: str, schema: type[T], venue_id: UUID, max_out: int = 2048) -> T:
        user = redact(user)  # the system prefix is our own fixed text
        s = self.s
        backend = self.small_backend if tier == "small" else self.backend
        if tier == "small":
            model, p_in, p_out = s.llm_model_small, s.llm_price_in_small, s.llm_price_out_small
        else:
            model, p_in, p_out = s.llm_model_mid, s.llm_price_in_mid, s.llm_price_out_mid
        # Worst case of the single attempt: a paid call is never retried.
        reserve = (len(system_prefix + user) / 2 * p_in + max_out * p_out) / 1e6

        # Reserve the worst case under the venue lock; the lock is released before the call.
        async with self.pool.connection() as conn, conn.transaction():
            await xact_lock(conn, f"llm-budget:{venue_id}")
            row = await (await conn.execute(_SPENT, (s.llm_monthly_cap_usd, venue_id))).fetchone()
            if row is None:
                raise BudgetExceeded(f"unknown venue {venue_id}")
            spent, cap = float(row[0]), float(row[1])
            if not (spent + reserve <= cap):  # NaN anywhere fails closed
                raise BudgetExceeded(f"venue {venue_id} llm cap {cap} reached")
            cur = await conn.execute(
                "insert into llm_calls (venue_id, role, model, tokens_in, tokens_out,"
                " duration_ms, cost_usd, error) values (%s, %s, %s, 0, 0, 0, %s, 'in_flight')"
                " returning id", (venue_id, role, model, reserve))
            call_id = (await cur.fetchone())[0]

        def cost_of(r: BackendResult) -> float:
            if r.cost_usd is not None:
                return r.cost_usd
            fresh = r.tokens_in - r.tokens_cache_read
            return (fresh * p_in + r.tokens_cache_read * p_in * 0.1 + r.tokens_out * p_out) / 1e6

        t0 = time.perf_counter()
        try:
            res = await backend.parse(model, system_prefix, user, schema, max_out)
        except BaseException as e:  # CancelledError too: never leave the row 'in_flight'
            if isinstance(e, Abstain):  # our own text
                error = f"Abstain: {e}"[:300]
            else:  # a provider's message can echo the request or credentials: type and status only
                status = getattr(e, "status_code", None)
                error = type(e).__name__ + (f" {status}" if status else "")
            used = e.usage if isinstance(e, Abstain) else None
            if used is None:  # what was billed is unknown: the reserve stays booked
                await self._finish(call_id, t0, 0, 0, 0, reserve, None, error)
            else:
                await self._finish(call_id, t0, used.tokens_in, used.tokens_out,
                                   used.tokens_cache_read, cost_of(used), used.request_id, error)
            if isinstance(e, Abstain) or not isinstance(e, Exception):
                raise
            raise Abstain(f"backend error: {type(e).__name__}") from e
        await self._finish(call_id, t0, res.tokens_in, res.tokens_out, res.tokens_cache_read,
                           cost_of(res), res.request_id, None)
        return res.parsed

    async def cap_reached(self, venue_id: UUID) -> bool:
        """True once the venue's spend this month has reached its cap (or the venue is gone)."""
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                _SPENT, (self.s.llm_monthly_cap_usd, venue_id))).fetchone()
        return row is None or not float(row[0]) < float(row[1])  # NaN fails closed

    async def _finish(self, call_id: int, t0: float, tokens_in: int, tokens_out: int,
                      cache_read: int, cost: float, request_id: str | None,
                      error: str | None) -> None:
        ms = int((time.perf_counter() - t0) * 1000)
        try:
            async with self.pool.connection() as conn:
                await conn.execute(
                    "update llm_calls set tokens_in = %s, tokens_out = %s, tokens_cache_read = %s,"
                    " cost_usd = %s, request_id = %s, error = %s, duration_ms = %s where id = %s",
                    (tokens_in, tokens_out, cache_read, cost, request_id, error, ms, call_id))
        except Exception:  # the reserved worst case is already booked, so the cap still holds
            log.exception("could not finalise llm_calls row %s", call_id)
