"""Compute ISO 4 journal abbreviations from the ISSN LTWA word table.

Usage: uv run python jobs/harvest_ltwa_abbrevs.py [--follow [--upto SEQ]]

One LTWA table download, then a full recompute of journals.short_title.
No API key; the ISSN Portal is paced by the bibliofabric client. Rerun
freely: only changed rows are written. --follow abbreviates only the
journals stamped since the last run and reuses a table fetched in the last
24 hours (harvest/follow.py); the bootstrap runs it beside the sweep.
"""

import asyncio
import json
import sys

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.follow import follow_args
from journal_browser.harvest.ltwa_abbrevs import harvest_ltwa_abbrevs


async def main() -> None:
    follow, upto, _ = follow_args(sys.argv[1:])
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_ltwa_abbrevs(session, follow=follow, upto=upto)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    asyncio.run(main())
