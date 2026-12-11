import json
from typing import Any

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def make_pool(url: str) -> AsyncConnectionPool:
    # Caller must `await pool.open()`; autocommit keeps each statement its own txn.
    # headroom: each WhatsApp dispatcher holds one connection and its send takes a second
    return AsyncConnectionPool(url, kwargs={"autocommit": True}, open=False, max_size=16)


async def xact_lock(conn: AsyncConnection, key: str) -> None:
    await conn.execute("select pg_advisory_xact_lock(hashtextextended(%s, 0))", (key,))
