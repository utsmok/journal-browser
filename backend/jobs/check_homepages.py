"""Check the journal homepages that sources disagree on (harvest/homepage_links.py).

Usage (from backend/):
    uv run python jobs/check_homepages.py [--limit N] [--ttl-days D]

Run it before the fusion pass: journals whose homepage link state changed
get fused again by the next incremental pass.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.homepage_links import CHECK_TTL_DAYS, check_homepages


async def main(limit: int | None, ttl_days: int) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await check_homepages(session, limit=limit, ttl_days=ttl_days)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="max homepages to check")
    parser.add_argument(
        "--ttl-days", type=int, default=CHECK_TTL_DAYS, help="days before a check is redone"
    )
    args = parser.parse_args()
    asyncio.run(main(args.limit, args.ttl_days))
