"""Shared CLI runner for ingestion jobs.

Usage inside a job module::

    from journal_browser.jobrunner import run_job

    async def main(session, limit):
        ...

    if __name__ == "__main__":
        run_job(main)
"""

import argparse
import asyncio

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings


def run_job(async_main, *, drop_guard: bool = False) -> None:
    """Parse --limit, open one session, run async_main(session, limit).

    ``drop_guard=True`` also parses --allow-drop and passes it to
    ``async_main(session, limit, allow_drop)``: jobs whose harvest names
    drop-guard count keys (harvest/common.run_harvest) can then accept a
    run that parses far fewer rows than the last full one."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None, help="cap records processed")
    if drop_guard:
        parser.add_argument(
            "--allow-drop",
            action="store_true",
            help="accept a >30% row-count drop against the last full run",
        )
    args = parser.parse_args()

    async def run() -> None:
        engine = create_async_engine(get_settings().database_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            if drop_guard:
                await async_main(session, args.limit, args.allow_drop)
            else:
                await async_main(session, args.limit)
        await engine.dispose()

    asyncio.run(run())
