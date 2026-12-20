"""Harvest re3data facts for jisc_repositories.

Usage (from backend/):
    uv run python jobs/harvest_re3data_repositories.py [--limit N] [--ttl-days D]
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.re3data_repositories import (
    RE3DATA_TTL_DAYS,
    harvest_re3data_repositories,
)


async def main(limit: int | None, ttl_days: int) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_re3data_repositories(session, limit=limit, ttl_days=ttl_days)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="max repositories to check")
    parser.add_argument(
        "--ttl-days", type=int, default=RE3DATA_TTL_DAYS, help="TTL rest window in days"
    )
    args = parser.parse_args()
    asyncio.run(main(args.limit, args.ttl_days))
