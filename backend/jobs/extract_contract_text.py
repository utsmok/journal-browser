"""Convert deal contract PDFs to stored contract text (offline Docling job).

Usage:
  uv run --group docling python jobs/extract_contract_text.py [--limit N]
      [--database-url postgresql://...]

Docling (torch plus layout models) lives in the optional uv group
`docling`, so this runs on a machine with RAM to spare, not in the backend
image. Point --database-url at the live database through an SSH tunnel;
the API serves the stored text with no restart. Safe to rerun: every PDF
is re-hashed, and only new or changed ones are converted.
"""

import argparse
import asyncio
import json

from journal_browser.config import get_settings
from journal_browser.harvest.contract_text import harvest_contract_text


async def main() -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database-url", default=None, help="SQLAlchemy URL override (e.g. an SSH tunnel)"
    )
    parser.add_argument("--limit", type=int, default=None, help="max deals this run")
    args = parser.parse_args()
    url = args.database_url or get_settings().database_url
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]
    engine = create_async_engine(url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_contract_text(session, limit=args.limit)
        await session.commit()
    await engine.dispose()
    print(json.dumps(stats, default=str))


if __name__ == "__main__":
    asyncio.run(main())
