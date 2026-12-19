"""Derive OpenAIRE work facts for one institution, then sweep its links.

uv run python jobs/derive_openaire_facts.py                       # default institution
uv run python jobs/derive_openaire_facts.py --institution rug     # by code
uv run python jobs/derive_openaire_facts.py --limit 200
uv run python jobs/derive_openaire_facts.py --ttl-days 30         # links refresh window

The derive folds stored payloads into openaire_work_facts; the links
sweep then fetches relation targets of confirmed DOI'd works whose
openaire_work_links rows are stale (TTL) or missing, through the Graph
links route.
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import resolve_institution
from journal_browser.harvest.openaire_facts import derive_openaire_facts
from journal_browser.harvest.openaire_links import harvest_openaire_links


async def main(session, institution, limit: int | None, ttl_days: int) -> None:
    stats = await derive_openaire_facts(session, institution, limit=limit)
    print(json.dumps(stats, indent=1, default=str))
    links = await harvest_openaire_links(session, institution, ttl_days=ttl_days, limit=limit)
    print(json.dumps(links, indent=1, default=str))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: env)")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--ttl-days", type=int, default=90, help="links freshness window")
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
