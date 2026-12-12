"""JUFO + HK-dir channel levels -> journals.

Usage: uv run python jobs/harvest_channel_levels.py

One JUFO massa dump download (about 4 MB) and one HK-dir table 851 bulk CSV
download (about 15 MB), then journals.jufo_* / journals.hkdir_* are stamped
through issn_map. Rerun freely: each run replaces the six columns from the
newest registers.
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.channel_levels import refresh_channel_levels
from journal_browser.logging_setup import configure_logging


async def main() -> None:
    configure_logging()
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await refresh_channel_levels(session)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    asyncio.run(main())
