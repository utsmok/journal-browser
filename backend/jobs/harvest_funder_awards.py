"""OpenAlex award harvest -> funder_awards.

Usage: uv run python jobs/harvest_funder_awards.py [--ttl-days 90]

Matches the distinct (funder, award) pairs in work_funders against the
OpenAlex awards endpoint and stores the grant records behind the funder
pages. Only pairs whose funder_awards row is missing or older than the
TTL (default 90, override with --ttl-days or JB_FUNDER_AWARDS_TTL_DAYS)
are fetched; the match phase costs one list request per 100 award numbers
and gates on the daily OpenAlex budget, the refresh phase uses $0
singleton GETs.
"""

import asyncio
import json
import os

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.funder_awards import harvest_funder_awards
from journal_browser.logging_setup import configure_logging


def _ttl_days() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ttl-days",
        type=int,
        # compose passes an unset variable through as "", which is the default.
        default=int(os.environ.get("JB_FUNDER_AWARDS_TTL_DAYS") or 90),
        help="re-check a pair when its last fetch is older than this",
    )
    args, _ = parser.parse_known_args(None)
    return max(args.ttl_days, 0)


async def main() -> None:
    configure_logging()
    ttl_days = _ttl_days()
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_funder_awards(session, ttl_days=ttl_days)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
