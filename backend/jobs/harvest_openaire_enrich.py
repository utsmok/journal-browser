"""Per-DOI OpenAIRE enrichment for one institution.

uv run python jobs/harvest_openaire_enrich.py                      # default institution
uv run python jobs/harvest_openaire_enrich.py --institution rug    # by code
uv run python jobs/harvest_openaire_enrich.py --limit 500
uv run python jobs/harvest_openaire_enrich.py --ttl-days 30        # refresh window
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.harvest.openaire_enrich import harvest_openaire_enrich


async def main(session, institution, limit: int | None, ttl_days: int) -> None:
    stats = await harvest_openaire_enrich(session, institution, ttl_days=ttl_days, limit=limit)
    print(json.dumps(stats, indent=1, default=str))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: env)")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--ttl-days", type=int, default=90, help="enrichment freshness window")
    args = parser.parse_args()

    async def run() -> None:
        engine = create_async_engine(get_settings().database_url)
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            await main(
                session,
                await resolve_institution(session, args.institution),
                args.limit,
                args.ttl_days,
            )
        await engine.dispose()

    asyncio.run(run())
