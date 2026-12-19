"""Opindx OJF scores -> opindx_journals.

Usage: uv run python jobs/harvest_opindx.py [--year 2024] [--limit 1000]

One Zenodo download of the newest ojf5_scores_<year>.csv (about 55 MB,
concept 23599869), stored in the landing dir, then that citation year's
rows are replaced wholesale. Rerun freely; each run refreshes one year.
`--year` pins an older year instead of the newest.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.opindx import harvest_opindx
from journal_browser.logging_setup import configure_logging
from journal_browser.services.opindx_discrepancies import store_page


async def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=None)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_opindx(session, year=args.year, limit=args.limit)
        page = await store_page(session)
        stats["discrepancies"] = page.total
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    asyncio.run(main())
