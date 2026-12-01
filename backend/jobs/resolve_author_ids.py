"""Resolve author identities (the ported cascade) for one institution —
or all hosted ones.

Gathers author profiles from stored work authorships (free singleton
gap-fill), runs the work-anchored cascade over work_pure_authors x
openalex_works, writes the author_identities review surface, enriches
works for resolved authors (budget-capped: stops cleanly once the
remaining budget falls below the JB_OPENALEX_RESERVE_USD reserve)
and re-projects the works store.

uv run python jobs/resolve_author_ids.py [--institution rug]
       [--listing-limit N] [--no-sweeps] [--sweep-budget N]
"""

import asyncio
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.author_ids import resolve_author_ids
from journal_browser.harvest.common import resolve_institution
from journal_browser.queries import get_active_institutions


async def main(
    code: str | None = None,
    listing_limit: int | None = None,
    no_sweeps: bool = False,
    sweep_budget: int | None = None,
) -> None:
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        if code:
            institutions = [await resolve_institution(session, code)]
        else:
            institutions = await get_active_institutions(session)
        stats = {}
        for institution in institutions:
            stats[institution.code or str(institution.id)] = await resolve_author_ids(
                session,
                institution,
                run_sweeps=not no_sweeps,
                listing_limit=listing_limit,
                sweep_budget=sweep_budget,
            )
    await engine.dispose()
    print(json.dumps(stats))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: all)")
    parser.add_argument("--listing-limit", type=int, default=None)
    parser.add_argument(
        "--no-sweeps",
        action="store_true",
        help="resolve against stored data only (no OpenAlex API calls)",
    )
    parser.add_argument(
        "--sweep-budget",
        type=int,
        default=None,
        help="cap the per-author works sweep at N authors (default: "
        "settings.openalex_author_sweep_max_authors)",
    )
    args = parser.parse_args()
    asyncio.run(main(args.institution, args.listing_limit, args.no_sweeps, args.sweep_budget))
