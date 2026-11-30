"""Crossref journal records: deposit volume trend and metadata coverage.

Usage: uv run python jobs/harvest_crossref_journals.py [--limit N]

One paced /journals/{issn} call per journal over a bounded pool: deal
journals plus the vouched population. Each run takes the limit oldest
entries, so a nightly or weekly run walks the pool over several runs.
Crossref 404s on DOAJ-only titles; those rows keep NULL data and are
stamped so they do not retry every run. Rerun freely.
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.crossref_journals import (
    DEFAULT_LIMIT,
    harvest_crossref_journals,
)


async def main(limit: int) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_crossref_journals(session, limit=limit)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    asyncio.run(main(parser.parse_args().limit))
