"""Stamp the bibliocanon venue fusion onto journals — no API calls.

Usage: uv run python jobs/fuse_venues.py [--full] [--issn-l ISSN-L ...]

Rebuilds journals.fused_has_apc, fused_oa_model and fused_provenance
from the stored DOAJ journal records and the stored OpenAlex source
payloads (harvest/venue_fusion.py). Incremental by default: only journals
whose DOAJ or OpenAlex input changed since the last fusion stamp are re-fused;
--full refuses every journal; --issn-l reruns a slice. Each batch runs
in its own transaction under the journals write lock, so the OpenAlex
sweep can interleave between batches. The pass records a harvest run
(source venue_fusion, entity journal), so the freshness table and the
cache epoch follow it.
"""

import asyncio
import contextlib
import json
import logging

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest.common import run_harvest
from journal_browser.harvest.follow import journals_write_lock
from journal_browser.harvest.venue_fusion import BATCH, fuse_venues

logger = logging.getLogger(__name__)


async def run(session_maker, full: bool, only: list[str] | None) -> dict[str, int]:
    async def body(ingest) -> dict[str, int]:  # type: ignore[no-untyped-def]
        totals = {
            "fused": 0,
            "with_charge_answer": 0,
            "with_oa_model": 0,
            "skipped_without_doaj_record": 0,
        }
        after = ""
        while True:
            async with session_maker() as session, session.begin():
                await journals_write_lock(session)
                stats, next_after = await session.run_sync(
                    lambda conn, at=after: fuse_venues(
                        conn, after=at, limit=BATCH, full=full, only=only
                    )
                )
            for key, value in stats.items():
                totals[key] += value
            if next_after is None:
                break
            after = next_after
            await asyncio.sleep(0)
        return totals

    async with session_maker() as session:
        return await run_harvest(
            "venue_fusion",
            "journal",
            "fusion",
            {"full": full, "only": sorted(only) if only else None},
            body,
            session,
        )


async def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--full", action="store_true", help="refuse every journal")
    parser.add_argument("--issn-l", nargs="+", default=None, help="fuse only these ISSN-Ls")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    engine = create_async_engine(get_settings().database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        totals = await run(maker, args.full, args.issn_l)
    finally:
        await engine.dispose()
    print(json.dumps(totals))
    return 0


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        raise SystemExit(asyncio.run(main()))
