"""Resolve flagged deal ISSNs through the ISSN Portal.

Usage: uv run python jobs/harvest_issn_portal.py [--limit N]

One Portal request per still-flagged deal ISSN; the client paces itself
to one request per second. Writes issn_map rows (source issn_portal) and
clears the needs_curation flag of rows whose ISSN-L resolves to a corpus
journal.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.issn_portal import harvest_issn_portal


async def main(limit: int | None) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_issn_portal(session, limit=limit)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="max ISSNs to try")
    asyncio.run(main(parser.parse_args().limit))
