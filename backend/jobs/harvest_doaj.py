"""Harvest the DOAJ journal CSV as the OA-model canon.

Usage: uv run python jobs/harvest_doaj.py [--follow [--upto SEQ]]

One CSV download lands verbatim, then every row denormalizes onto journals
(DOAJ APC declaration -> gold/diamond canon, journal URL -> canon
homepage). OA candidates without a match stamp doaj_in_doaj=false, so the
classification can trust the flag. Rerun freely: it is a full refresh.
--follow matches only the journals stamped since the last run and reuses a
CSV fetched in the last 24 hours (harvest/follow.py); the bootstrap runs it
beside the journals sweep.
"""

import asyncio
import json
import sys

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.doaj import harvest_doaj
from journal_browser.harvest.follow import follow_args


async def main() -> None:
    follow, upto, _ = follow_args(sys.argv[1:])
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_doaj(session, follow=follow, upto=upto)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    asyncio.run(main())
