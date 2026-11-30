"""Resolve ROR registry links for publishers.

Usage: uv run python jobs/harvest_publisher_ror.py [--limit N]

External-id matching through the bibliofabric.ror client (Wikidata and
GRID ids from the OpenAlex publisher payload), plus a conservative
exact-name pass whose candidates are logged, not written.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.publisher_ror import harvest_publisher_ror


async def main(limit: int | None) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_publisher_ror(session, limit=limit)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="max publishers to try")
    asyncio.run(main(parser.parse_args().limit))
