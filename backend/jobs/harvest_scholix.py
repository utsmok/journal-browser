"""Scholix links: institutional work DOIs -> datasets and software.

Usage: uv run python jobs/harvest_scholix.py [--institution ut] [--limit 500]

Asks Scholexplorer for dataset/software links of works whose DOI was never
asked before (works.scholix_checked_at), filling research_outputs and
work_research_links. One request per DOI; the host allows about one
request per second, so a run covers JB_SCHOLIX_LIMIT (default 500) DOIs
and the nightly wave eats the backlog over time. Idempotent.
"""

import argparse
import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.harvest.research_outputs import harvest_scholix_links


async def main(institution, limit: int | None) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_scholix_links(session, institution.id, limit)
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
