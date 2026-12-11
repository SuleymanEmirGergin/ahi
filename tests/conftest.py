import asyncio
import sys
from pathlib import Path

import psycopg
import pytest
from dbguard import UnsafeDatabase, check_connected_database, url_path_is_test

from gishem.config import Settings
from gishem.db import make_pool

# psycopg async cannot run on the Windows Proactor loop.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

DB = Path(__file__).resolve().parent.parent / "db"


def _settings() -> Settings:
    return Settings(customer_hash_salt="test-salt")


@pytest.fixture
async def conn():
    url = _settings().test_database_url
    if not url_path_is_test(url):
        pytest.exit(f"refusing to reset non-test database: {url}")
    async with await psycopg.AsyncConnection.connect(url, autocommit=True) as c:
        try:
            await check_connected_database(c)
        except UnsafeDatabase as e:
            pytest.exit(f"refusing to reset: {e}")
        await c.execute("drop schema public cascade; create schema public;")
        for name in ("schema.sql", "vekalet.sql"):
            if (DB / name).exists():
                await c.execute((DB / name).read_text(encoding="utf-8"))
        yield c


@pytest.fixture
async def pool(conn):
    # `conn` has already checked the database name and reset the schema.
    p = make_pool(_settings().test_database_url)
    await p.open()
    try:
        yield p
    finally:
        await p.close()


@pytest.fixture
async def venue(conn):
    cur = await conn.execute(
        "insert into venues (slug, name, kind, city, status) values"
        " ('ornek-donerci', 'Örnek Dönerci', 'lokanta', 'İstanbul', 'demo') returning id")
    return (await cur.fetchone())[0]
