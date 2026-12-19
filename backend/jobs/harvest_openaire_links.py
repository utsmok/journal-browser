"""OpenAIRE Graph links of institutional works -> openaire_work_links.

uv run python jobs/harvest_openaire_links.py                       # every active institution
uv run python jobs/harvest_openaire_links.py --institution ut      # by code
uv run python jobs/harvest_openaire_links.py --limit 0             # every due work (backfill)
uv run python jobs/harvest_openaire_links.py --ttl-days 30         # refresh window

Fetches, through the Graph links route, the relation targets of up to
--limit confirmed DOI'd works per institution whose links were never
fetched or are older than the TTL, oldest first, and stamps
openaire_work_facts.links_fetched_at. One request per work: the route
takes one source DOI, and OpenAIRE allows about 7,200 requests an hour,
so a full pass over 90,000 works takes about 14 hours. The nightly wave
keeps the default limit; run a backfill once with --limit 0. A run lock
makes a second run exit at once, so a backfill and the nightly run never
share the rate limit. Idempotent.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest import cited_works
from journal_browser.harvest.common import resolve_institution
from journal_browser.harvest.openaire_links import RUN_LOCK_KEY, harvest_openaire_links
from journal_browser.queries import get_active_institutions


async def main(code: str | None, limit: int | None, ttl_days: int) -> None:
    engine = create_async_engine(get_settings().database_url)
    lock = await cited_works.acquire_run_lock(engine, RUN_LOCK_KEY)
    if lock is None:
        await engine.dispose()
        # Not an error: a backfill is running and covers this run's works.
        print(f"openaire_links: another run holds lock {RUN_LOCK_KEY}; skipping")
        return
    try:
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
    finally:
        await cited_works.release_run_lock(lock, RUN_LOCK_KEY)
        await engine.dispose()
    print(json.dumps(stats, indent=1, default=str))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: all)")
    # A nightly time budget, not an API cap: 2,000 works take about 19
    # minutes (2026-12-19). Oldest stamps go first, so after a backfill the
    # works that come due together spread over the following nights.
    parser.add_argument(
        "--limit", type=int, default=2000, help="works per institution (0: every due work)"
    )
    parser.add_argument("--ttl-days", type=int, default=90, help="links freshness window")
    args = parser.parse_args()
    asyncio.run(main(args.institution, args.limit or None, args.ttl_days))
