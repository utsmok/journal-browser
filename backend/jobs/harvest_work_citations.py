"""Per-DOI OpenCitations citation-count sweep -> work_citation_counts.

Usage: uv run python jobs/harvest_work_citations.py
       [--ttl-days 30] [--limit N]

Refetches a DOI when its count row is older than the TTL (default 30,
override with --ttl-days or JB_WORK_CITATIONS_TTL_DAYS); DOIs checked
more recently are skipped.
"""

import asyncio
import json
import os

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.work_citations import harvest_work_citations
from journal_browser.logging_setup import configure_logging


def _args() -> tuple[int, int | None]:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ttl-days",
        type=int,
        # compose passes an unset variable through as "", which is the default.
        default=int(os.environ.get("JB_WORK_CITATIONS_TTL_DAYS") or 30),
        help="refetch a DOI when its last OpenCitations check is older than this",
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
        stats = await harvest_work_citations(session, ttl_days=ttl_days, limit=limit)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
