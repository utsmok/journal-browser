"""Load DOAJ's withdrawn-journals change log.

Usage: uv run python jobs/load_doaj_withdrawals.py

Two workbook downloads (the current change log and the frozen 2014-2024
one, see websources/doaj_changelog/README.md), Withdrawn tabs parsed and
loaded full-replace into doaj_withdrawals. Rerun freely.
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.journal_integrity import load_doaj_withdrawals


async def main() -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await load_doaj_withdrawals(session)
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    asyncio.run(main())
