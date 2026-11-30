"""Scholix links: institutional work DOIs -> datasets and software.

Usage: uv run python jobs/harvest_scholix.py [--institution ut] [--limit 1500]

Asks Scholexplorer for dataset/software links of the institution's works
that are due for a check: works never asked before, then works whose last
check is older than JB_SCHOLIX_TTL_DAYS (default 365). The run takes at most
--limit works, else JB_SCHOLIX_LIMIT (default 1500), two requests each at
about one request per second, and stamps works.scholix_checked_at. The
nightly wave works through the corpus over as many nights as it needs.
Without --institution the job runs for every active institution. Idempotent.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.harvest.research_outputs import harvest_scholix_links
from journal_browser.queries import get_active_institutions


async def main(code: str | None = None, limit: int | None = None) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        if code:
            institutions = [await resolve_institution(session, code)]
        else:
            institutions = await get_active_institutions(session)
        stats = {}
        for institution in institutions:
            stats[institution.code or str(institution.id)] = await harvest_scholix_links(
                session, institution.id, limit
            )
            await session.commit()
    await engine.dispose()
    print(json.dumps(stats, indent=1, default=str))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: all)")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    asyncio.run(main(args.institution, args.limit))
