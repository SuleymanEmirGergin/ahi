from urllib.parse import urlparse

import psycopg


class UnsafeDatabase(Exception):
    pass


def url_path_is_test(url: str) -> bool:
    return urlparse(url).path.rstrip("/").endswith("_test")


async def check_connected_database(conn: psycopg.AsyncConnection) -> None:
    # libpq honours ?dbname=..., so the URL path alone cannot be trusted.
    name = (await (await conn.execute("select current_database()")).fetchone())[0]
    if not name.endswith("_test"):
        raise UnsafeDatabase(f"connected to non-test database: {name}")
