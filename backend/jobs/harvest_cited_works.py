"""Cited-works harvest (docs/plans/cited-works.md): store which works the
institution's researchers cite, and the metadata of every cited work.

Steps, run in this order by default:
  seed        citing_work_refs rows for the institution's citable works
  references  fetch the reference lists of every due citing work
  cited       fetch the metadata of every due cited work (batched, $0
              singleton GETs; raw payloads into source_records)
  publishers  cache the publisher lineage ids of the stored lineages
  project     rebuild cited_reference_facts and bump the cache epoch

Usage: uv run python jobs/harvest_cited_works.py
Usage: uv run python jobs/harvest_cited_works.py --institution ut
Usage: uv run python jobs/harvest_cited_works.py --step cited --limit 5000
Usage: uv run python jobs/harvest_cited_works.py --reproject
Usage: uv run python jobs/harvest_cited_works.py --project-only

--limit caps the cited step's fetches this run (default: no cap; the
nightly wave passes JB_CITED_WORKS_NIGHTLY_LIMIT). --reproject rebuilds
the cited_works projections from the stored payloads without API calls.
SIGINT/SIGTERM stop the fetch loops after the current batch; stats print
either way. The first backfill runs by hand; afterwards the job joins the
nightly wave, where the TTL rules keep each run small.
"""

import asyncio
import json
import logging
import signal
from typing import Any

from bibliofabric.openalex import OpenAlexClient, OpenAlexSettings
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest import cited_works
from journal_browser.harvest.common import resolve_institution
from journal_browser.logging_setup import configure_logging

logger = logging.getLogger("journal_browser.jobs.harvest_cited_works")

STEP_NAMES = ("seed", "references", "cited", "publishers", "project")


def _client() -> OpenAlexClient:
    """OpenAlex client paced for this backfill: the key's ceiling is 30
    requests per second, the default 20 leaves room for the waves."""
    settings = get_settings()
    return OpenAlexClient(
        settings=OpenAlexSettings(
            max_requests_per_second=settings.cited_works_rps,
            max_concurrency=20,
        ),
        api_key=settings.openalex_api_key or None,
    )


def _stop_flag() -> Any:
    """A stop() callable set by SIGINT/SIGTERM; the fetch loops check it
    between batches."""
    flagged = {"stop": False}

    def _set(signum: int, _frame: Any) -> None:
        flagged["stop"] = True
        logger.warning("cited_works: signal %s received; stopping after this batch", signum)

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, _set)

    return lambda: flagged["stop"]


async def main(
    institution: str | None, step: str | None, limit: int | None, reproject: bool
) -> None:
    configure_logging()
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    stats: dict[str, Any] = {}
    async with maker() as session:
        inst = await resolve_institution(session, institution)
        stop = _stop_flag()
        if reproject:
            stats["reproject"] = await cited_works.reproject(session)
        if step is None or step == "seed":
            stats["seed"] = await cited_works.seed(session, inst, settings.cited_works_from_year)
            await session.commit()
        if step in (None, "references", "cited", "publishers"):
            async with _client() as client:
                if step in (None, "references"):
                    stats["references"] = await cited_works.references(
                        session, inst, client, stop=stop
                    )
                if step in (None, "cited"):
                    stats["cited"] = await cited_works.cited(
                        session, client, stats, limit, inst, stop=stop
                    )
                if step in (None, "publishers"):
                    stats["publishers"] = await cited_works.publishers(session, client, stats)
        if step is None or step == "project":
            stats["project"] = await cited_works.project(session, inst)
    await engine.dispose()
    print(json.dumps(stats, indent=1, default=str))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: home)")
    parser.add_argument(
        "--step",
        choices=STEP_NAMES,
        default=None,
        help="run one step only (default: all five in order)",
    )
    parser.add_argument(
        "--limit", type=int, default=None, help="max cited works fetched this run (default: no cap)"
    )
    parser.add_argument(
        "--reproject",
        action="store_true",
        help="rebuild cited_works projections from stored payloads, no API calls",
    )
    parser.add_argument(
        "--project-only", action="store_true", help="rebuild cited_reference_facts only"
    )
    args = parser.parse_args()
    if args.project_only:
        args.step = "project"

    asyncio.run(main(args.institution, args.step, args.limit, args.reproject))
