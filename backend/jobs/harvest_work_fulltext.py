"""Per-DOI Europe PMC full-text sweep -> work_fulltext_links.

Usage: uv run python jobs/harvest_work_fulltext.py
       [--ttl-days 90] [--limit N]

Refetches a DOI when its stored answer is older than the TTL (default
90, override with --ttl-days or JB_WORK_FULLTEXT_TTL_DAYS); DOIs
answered more recently are skipped. An empty search is an answer too
(the work is not in PubMed).
"""

import asyncio
import json
import os

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.work_fulltext import harvest_work_fulltext
from journal_browser.logging_setup import configure_logging


def _args() -> tuple[int, int | None]:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ttl-days",
        type=int,
        # compose passes an unset variable through as "", which is the default.
        default=int(os.environ.get("JB_WORK_FULLTEXT_TTL_DAYS") or 90),
        help="refetch a DOI when its last Europe PMC answer is older than this",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="process at most this many DOIs (default: all eligible)",
    )
    parsed, _ = parser.parse_known_args()
    return max(parsed.ttl_days, 0), parsed.limit


async def main() -> None:
    configure_logging()
    ttl_days, limit = _args()
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_work_fulltext(session, ttl_days=ttl_days, limit=limit)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
