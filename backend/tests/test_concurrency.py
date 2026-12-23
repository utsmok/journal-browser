"""The two connection pools of the API (db.py)."""

import asyncio

from sqlalchemy import text

from conftest import requires_db
from journal_browser import db as db_module
from journal_browser.config import reset_settings_cache
from journal_browser.services.concurrency import together


@requires_db
async def test_parallel_queries_finish_when_every_request_connection_is_held(
    db_engine, monkeypatch
):
    """Requests that hold every connection of the pool still get their
    parallel queries: those come from the inner pool."""
    monkeypatch.setenv("JB_DB_POOL_SIZE", "2")
    monkeypatch.setenv("JB_DB_MAX_OVERFLOW", "0")
    monkeypatch.setenv("JB_DB_POOL_TIMEOUT", "2")
    reset_settings_cache()
    db_module.get_engine()
    holding = asyncio.Barrier(2)

    async def request() -> list[int]:
        async for session in db_module.get_session():
            await session.execute(text("SELECT 1"))
            await holding.wait()

            async def one(own) -> int:
                return await own.scalar(text("SELECT 1"))

            return await together(session, [one] * 3)
        return []

    try:
        assert await asyncio.gather(request(), request()) == [[1, 1, 1], [1, 1, 1]]
    finally:
        await db_module.dispose_engines()
        reset_settings_cache()
