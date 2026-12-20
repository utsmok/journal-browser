"""Refresh journals: seed deal ISSNs + delta of works-referenced journals.

Usage: uv run python jobs/harvest_journals.py [--seed-deals-only] [--sweep-all] [--refresh]
                                             [--refresh-stale]

Default is the credit-free route: keyless deal seed + paced singleton
delta for works-referenced journals missing from the table (singleton
GETs bill $0; list pages cost $0.0001). --sweep-all runs the full listing
sweep (costs credits): the first boot runs it, and a rerun continues an
interrupted or paused sweep from its stored cursor. --refresh re-fetches
every stored journal via $0 singleton GETs (for upstream corrections such
as citation re-matches) instead of the delta. --refresh-stale re-fetches
stored journals whose latest payload is older than 30 days, oldest first,
capped at 40k per run (the weekly wave's route: the corpus rotates in
about seven weekly runs, and upstream host_organization corrections keep
landing). Journals where OpenAlex is on one side of a listed disagreement
go first once their payload is older than 7 days, so the public
discrepancy page shows a current OpenAlex value. All routes stop cleanly
once the daily budget falls below the
JB_OPENALEX_RESERVE_USD reserve; a stopped sweep registers itself as
paused and jobs/resume_paused.py continues it after the 00:00 UTC reset.
"""

import asyncio
import json
import sys

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.openalex_journals import harvest_journals, refresh_publisher_links
from journal_browser.logging_setup import configure_logging
from journal_browser.models import Journal
from journal_browser.services.search import WORKS_CUTOFF

REFRESH_STALE_DAYS = 30
# 40k per weekly run: free singleton GETs; the 2026-11-17 full refresh
# sustained ~7.6/s, so one slice takes about 90 minutes. About 15k of it
# goes to the weekly recheck of disputed journals, and the rest rotates
# the ~178k corpus in about seven weekly runs.
REFRESH_STALE_LIMIT = 40_000


async def corpus_counts(session) -> dict[str, int]:
    in_cut = await session.scalar(select(func.count()).select_from(Journal).where(WORKS_CUTOFF))
    total = await session.scalar(select(func.count()).select_from(Journal))
    return {"cutoff": int(in_cut or 0), "all": int(total or 0)}


async def main() -> None:
    configure_logging()

    seed_only = "--seed-deals-only" in sys.argv
    sweep_all = "--sweep-all" in sys.argv
    refresh = "--refresh" in sys.argv
    refresh_stale = "--refresh-stale" in sys.argv
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        stats = await harvest_journals(
            session,
            seed_only=seed_only,
            sweep_all=sweep_all,
            refresh_existing=refresh,
            refresh_stale_days=REFRESH_STALE_DAYS if refresh_stale else None,
            refresh_stale_limit=REFRESH_STALE_LIMIT,
        )
        linked = await refresh_publisher_links(session)
        counts = await corpus_counts(session)
        await session.commit()
    await engine.dispose()
    print(json.dumps({"sweep": stats, "publishers_linked": linked, "corpus": counts}))


if __name__ == "__main__":
    asyncio.run(main())
