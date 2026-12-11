"""python -m vekalet.cli init | schema | load <shop.json> | reset | tamper <row_id>"""
import asyncio
import sys
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from vekalet.mandate import load_shop
from vekalet.settings import VSettings
from vekalet.store import save_mandate

DB = Path(__file__).resolve().parent.parent / "db"
SHOP = Path(__file__).resolve().parent.parent / "data" / "shop.json"


async def load(c, path: str) -> None:
    info, m = load_shop(path)
    row = await (await c.execute(
        "insert into venues (slug, name, kind, city, status) values (%s, %s, 'lokanta', 'İstanbul',"
        " 'demo') on conflict (slug) do update set name = excluded.name returning id",
        (info.slug, info.name))).fetchone()
    await save_mandate(c, row[0], m)
    print(f"yüklendi: {info.name}, vekâlet sürüm {m.version}")


async def reset(c) -> None:
    await c.execute("truncate v_orders, v_quotes, owner_requests, ledger, mandates")
    await c.execute("delete from kv where key in ('ledger_head', 'kill')")
    await load(c, str(SHOP))


async def schema(c) -> None:
    exists = await (await c.execute("select to_regclass('public.ledger')")).fetchone()
    if exists[0] is None:
        for name in ("schema.sql", "vekalet.sql"):
            await c.execute((DB / name).read_text(encoding="utf-8"))
        print("şema kuruldu")


async def tamper(c, row_id: int) -> None:
    await c.execute("update ledger set payload = payload || %s where id = %s",
                    (Jsonb({"total": "1.00"}), row_id))
    print(f"satır {row_id} değiştirildi")


async def main(args: list[str]) -> None:
    async with await psycopg.AsyncConnection.connect(VSettings().database_url, autocommit=True) as c:
        match args:
            case ["schema"]:
                await schema(c)
            case ["init"]:  # container start: schema and sample shop only on an empty database
                await schema(c)
                if (await (await c.execute("select count(*) from mandates")).fetchone())[0] == 0:
                    await load(c, str(SHOP))
            case ["load", path]:
                await load(c, path)
            case ["reset"]:
                await reset(c)
            case ["tamper", row_id]:
                await tamper(c, int(row_id))
            case _:
                print(__doc__)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main(sys.argv[1:]))
