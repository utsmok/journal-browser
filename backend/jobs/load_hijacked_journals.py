"""Load the Retraction Watch Hijacked Journal Checker sheet.

Usage: uv run python jobs/load_hijacked_journals.py

One sheet download (the checker's public Google Sheet export, see
websources/hijacked/README.md), parsed and loaded full-replace into
hijacked_journal_entries. Rerun freely: a repeat load replaces the table
with identical rows.
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.journal_integrity import load_hijacked


async def main() -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await load_hijacked(session)
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    asyncio.run(main())
