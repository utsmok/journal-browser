"""DataCite rung of the work-enrichment ladder.

Usage: uv run python jobs/harvest_enrich_datacite.py [--institution ut] [--limit 100]

DOIs the OpenAlex and Crossref rungs both missed go to doi.org's
registration-agency route; DataCite-registered ones get their record
fetched, the rest get a "missing" stamp. Idempotent: stamped DOIs are
never asked again. Runs in source_wave.sh right after enrich.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.harvest.enrich_datacite import enrich_datacite


async def run(institution, limit: int | None) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await enrich_datacite(session, institution.id, limit)
        await session.commit()
    await engine.dispose()
    print(json.dumps({"institution": institution.code, **stats}, indent=1, default=str))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: env)")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    async def main() -> None:
        engine = create_async_engine(get_settings().database_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            institution = await resolve_institution(session, args.institution)
            await run(institution, args.limit)
        await engine.dispose()

    asyncio.run(main())
