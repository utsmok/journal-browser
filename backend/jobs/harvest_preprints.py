"""Preprint and published-DOI backfill for DOI-less works.

Usage: uv run python jobs/harvest_preprints.py [--institution ut] [--limit 100]

arXiv title search for DOI-less articles and preprints (candidates only;
a title match needs pg_trgm similarity >= 0.8), plus bioRxiv/medRxiv
published-article links for works with a 10.1101 DOI. Idempotent: works
with an arxiv or rxiv identity row are skipped. Runs in source_wave.sh.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.harvest.preprints import backfill_preprints


async def main(institution, limit: int | None) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await backfill_preprints(session, institution.id, limit)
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
