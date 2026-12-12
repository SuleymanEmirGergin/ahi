"""python -m vekalet.serve: uvicorn with the selector loop psycopg needs on Windows."""
import asyncio
import os
import sys

import uvicorn

if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    uvicorn.run("vekalet.app:app", host="0.0.0.0", port=int(os.environ.get("PORT", 8000)),
                loop="none", access_log=False)  # request paths carry the URL tokens
