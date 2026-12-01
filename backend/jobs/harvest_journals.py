"""Refresh journals: seed deal ISSNs + delta of works-referenced journals.

Usage: uv run python jobs/harvest_journals.py [--seed-deals-only] [--sweep-all] [--refresh]

Default is the credit-free route: keyless deal seed + paced singleton
delta for works-referenced journals missing from the table (singleton
GETs bill $0; list pages cost $0.0001). --sweep-all
runs the full listing sweep (costs credits) — a rare manual operation,
not a per-refresh step. --refresh re-fetches every stored journal via
$0 singleton GETs (for upstream corrections such as citation
re-matches) instead of the delta. All routes stop cleanly once the
daily budget falls below the JB_OPENALEX_RESERVE_USD reserve.
"""

import asyncio
import json

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.openalex_journals import harvest_journals, refresh_publisher_links
from journal_browser.logging_setup import configure_logging
from journal_browser.models import Journal
from journal_browser.services.search import WORKS_CUTOFF


async def corpus_counts(session) -> dict[str, int]:
    in_cut = await session.scalar(select(func.count()).select_from(Journal).where(WORKS_CUTOFF))
    total = await session.scalar(select(func.count()).select_from(Journal))
    return {"cutoff": int(in_cut or 0), "all": int(total or 0)}


async def main() -> None:
    import sys

    configure_logging()

    seed_only = "--seed-deals-only" in sys.argv
    sweep_all = "--sweep-all" in sys.argv
    refresh = "--refresh" in sys.argv
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_journals(
            session, seed_only=seed_only, sweep_all=sweep_all, refresh_existing=refresh
        )
        linked = await refresh_publisher_links(session)
        counts = await corpus_counts(session)
        await session.commit()
    await engine.dispose()
    print(json.dumps({"sweep": stats, "publishers_linked": linked, "corpus": counts}))
    if sweep_all and (counts["all"] == 0 or stats["delta"].get("openalex_reserve_stop")):
        # A sweep that stored nothing (missing OPENALEX_API_KEY) or stopped at
        # the OpenAlex budget reserve leaves a partial universe that no later
        # wave completes, so it must fail the bootstrap. The sweep commits per
        # page; rerun it after the 00:00 UTC budget reset.
        raise SystemExit(
            "harvest_journals: --sweep-all did not finish (no OpenAlex key or "
            "daily budget spent); rerun it after the budget resets at 00:00 UTC"
        )


if __name__ == "__main__":
    asyncio.run(main())
