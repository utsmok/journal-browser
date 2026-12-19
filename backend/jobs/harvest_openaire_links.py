"""OpenAIRE Graph links of institutional works -> openaire_work_links.

uv run python jobs/harvest_openaire_links.py                       # every active institution
uv run python jobs/harvest_openaire_links.py --institution ut      # by code
uv run python jobs/harvest_openaire_links.py --limit 500           # works per institution
uv run python jobs/harvest_openaire_links.py --ttl-days 30         # refresh window

Fetches, through the Graph links route, the relation targets of up to
--limit confirmed DOI'd works per institution whose links were never
fetched or are older than the TTL, oldest first, and stamps
openaire_work_facts.links_fetched_at. One request per work; the nightly
wave works through the corpus over as many nights as it needs.
Idempotent.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.harvest.openaire_links import harvest_openaire_links
from journal_browser.queries import get_active_institutions


async def main(code: str | None, limit: int, ttl_days: int) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        if code:
            institutions = [await resolve_institution(session, code)]
        else:
            institutions = await get_active_institutions(session)
        stats = {}
        for institution in institutions:
            stats[institution.code or str(institution.id)] = await harvest_openaire_links(
                session, institution, ttl_days=ttl_days, limit=limit
            )
    await engine.dispose()
    print(json.dumps(stats, indent=1, default=str))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: all)")
    # 2,000 works take about 19 minutes (2026-12-19); the oldest stamps go
    # first, so about 1,000 a night keeps a 90-day cycle on 90,000 works.
    parser.add_argument("--limit", type=int, default=2000, help="works per institution")
    parser.add_argument("--ttl-days", type=int, default=90, help="links freshness window")
    args = parser.parse_args()
    asyncio.run(main(args.institution, args.limit, args.ttl_days))
