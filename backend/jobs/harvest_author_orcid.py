"""ORCID sync for authors, per institution or all hosted ones.

For authors that carry an ORCID, reads their ORCID record (works and
employments sections), matches work DOIs against the institution's
works, and stores employment affiliations. For authors without one,
runs the bounded expanded_search discovery that lands candidates only.
Runs before resolve_author_ids in refresh_wave.sh so the identity
cascade reads fresh evidence the same night.

uv run python jobs/harvest_author_orcid.py [--institution rug]
       [--no-discovery] [--refresh]
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.author_orcid import harvest_author_orcid
from journal_browser.harvest.common import resolve_institution
from journal_browser.queries import get_active_institutions


async def main(code: str | None = None, no_discovery: bool = False, refresh: bool = False) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        if code:
            institutions = [await resolve_institution(session, code)]
        else:
            institutions = await get_active_institutions(session)
        stats = {}
        for institution in institutions:
            stats[institution.code or str(institution.id)] = await harvest_author_orcid(
                session,
                institution,
                discover=not no_discovery,
                refresh=refresh,
            )
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: all)")
    parser.add_argument(
        "--no-discovery",
        action="store_true",
        help="skip the expanded_search pass for authors without an ORCID",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="ignore the TTL and re-read every stored ORCID record",
    )
    args = parser.parse_args()
    asyncio.run(main(args.institution, args.no_discovery, args.refresh))
