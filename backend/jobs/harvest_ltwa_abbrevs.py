"""Compute ISO 4 journal abbreviations from the ISSN LTWA word table.

Usage: uv run python jobs/harvest_ltwa_abbrevs.py

One LTWA table download, then a full recompute of journals.short_title.
No API key; the ISSN Portal is paced by the bibliofabric client. Rerun
freely: only changed rows are written.
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.ltwa_abbrevs import harvest_ltwa_abbrevs


async def main() -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_ltwa_abbrevs(session)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    asyncio.run(main())
