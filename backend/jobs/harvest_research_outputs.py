"""Datasets and software: creator-ORCID sweep for one institution.

Usage: uv run python jobs/harvest_research_outputs.py [--institution ut] [--limit 500]

Searches DataCite and Zenodo for records naming the institution, keeps
those whose creators carry an author's ORCID, and fills research_outputs +
research_output_authors. Idempotent: rows upsert by DOI, edges by key.
Runs in source_wave.sh per institution.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.harvest.research_outputs import harvest_research_outputs


async def main(institution, limit: int | None) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_research_outputs(session, institution.id, institution.name, limit)
        await session.commit()
    await engine.dispose()
    print(json.dumps({"institution": institution.code, **stats}, indent=1, default=str))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: env)")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    async def run() -> None:
        engine = create_async_engine(get_settings().database_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            institution = await resolve_institution(session, args.institution)
            await main(institution, args.limit)
        await engine.dispose()

    asyncio.run(run())
