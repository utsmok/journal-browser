"""Rebuild the per-journal archive holdings table (journal_archives).

Usage: uv run python jobs/harvest_preservation.py [--skip-portico]

One run covers all three sources: the Portico e-journals.xlsx holdings
download, the DOAJ persistence values already stored on journals, and the
Crossref work `archive` names aggregated from the stored work payloads in
source_records. Idempotent: rows of every processed source are deleted and
rewritten; --skip-portico refreshes only DOAJ + Crossref rows and leaves
the landed Portico rows alone. Wire-in: weekly source wave, after doaj.
"""

import asyncio
import json
import sys

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.preservation import harvest_preservation


async def main() -> None:
    skip_portico = "--skip-portico" in sys.argv[1:]
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_preservation(session, skip_portico=skip_portico)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    asyncio.run(main())
