"""Cited-works harvest (docs/plans/cited-works.md): store which works the
institution's researchers cite, and the metadata of every cited work.

Steps, run in this order by default:
  seed        citing_work_refs rows for the institution's citable works
  references  fetch the reference lists of every due citing work
              (--citing-year narrows both this step and the next)
  jats-refs   read the reference list of the article's own document in
              Europe PMC for citing works OpenAlex holds no references
              for, then queue the cited ids
  cited       fetch the metadata of every due cited work ($0 singleton
              GETs; --bulk takes one list request per 100 ids instead, at
              $0.0001 each; raw payloads into source_records)
  publishers  cache the publisher lineage ids of the stored lineages
  project     rebuild cited_reference_facts and bump the cache epoch
Usage: uv run python jobs/harvest_cited_works.py
Usage: uv run python jobs/harvest_cited_works.py --institution ut
Usage: uv run python jobs/harvest_cited_works.py --citing-year 2025 --bulk --no-limit
Usage: uv run python jobs/harvest_cited_works.py --step cited --limit 5000
Usage: uv run python jobs/harvest_cited_works.py --reproject
Usage: uv run python jobs/harvest_cited_works.py --project-only

--limit caps the cited step's fetches this run (default: the nightly cap
JB_CITED_WORKS_NIGHTLY_LIMIT; --no-limit lifts it, and --limit 0 lifts it
too). --bulk spends list requests, so it is for a backfill by hand, never
the nightly wave; it stops at the daily budget reserve like every priced
stage. --reproject rebuilds the cited_works projections from the stored
payloads, then the facts table, and exits; it never builds an OpenAlex
client, so it makes no API calls. --step publishers ends with the facts
projection. SIGINT/SIGTERM stop the fetch loops after the current batch;
stats print either way.

Runs are mutually exclusive: the job takes a session-level advisory lock
(pg_try_advisory_lock, key in cited_works.RUN_LOCK_KEY) for its whole
lifetime, and a second concurrent run exits naming the lock. The job is
out of the nightly wave for now — a full backfill takes days, and TTL
refreshes run by hand — and bootstrap starts it only on a fresh database.
"""

import asyncio
import json
import logging
import signal
from collections.abc import Awaitable, Callable
from typing import Any

from bibliofabric.europepmc import EuropePmcClient, EuropePmcSettings
from bibliofabric.openalex import OpenAlexClient, OpenAlexSettings
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest import cited_references_jats, cited_works
from journal_browser.harvest.common import resolve_institution
from journal_browser.logging_setup import configure_logging

logger = logging.getLogger("journal_browser.jobs.harvest_cited_works")

STEP_NAMES = ("seed", "references", "jats-refs", "cited", "publishers", "project")


def _client() -> OpenAlexClient:
    """OpenAlex client paced for this backfill: the key's ceiling is 30
    requests per second, the default 20 leaves room for the waves."""
    settings = get_settings()
    return OpenAlexClient(
        settings=OpenAlexSettings(
            max_requests_per_second=settings.cited_works_rps,
            max_concurrency=20,
            # OpenAlex answers a merged id with a 302 when its usual
            # 200-with-new-id convenience is off; follow the redirect so
            # the fetch resolves instead of failing on an empty body.
            follow_redirects=True,
        ),
        api_key=settings.openalex_api_key or None,
    )


def _europepmc_client() -> EuropePmcClient:
    """Europe PMC client paced like the mapper's (services/mapper/clients
    .py: shared pacing, 30 s timeout, the client's 3 requests per second).
    The job cannot import the mapper's pool: it writes request logs for
    a project."""
    settings = get_settings()
    return EuropePmcClient(
        settings=EuropePmcSettings(shared_pacing=True, timeout=30.0),
        mailto=settings.contact_email or None,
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


async def _named_step(name: str, run: Callable[[], Awaitable[Any]]) -> Any:
    """Await one step run and name the step in any failure (AGENTS.md:
    harvest jobs are idempotent and fail by naming their step)."""
    try:
        return await run()
    except Exception as exc:
        raise RuntimeError(f"cited_works {name}: {exc}") from exc


async def main(
    institution: str | None,
    step: str | None,
    limit: int | None,
    reproject: bool,
    citing_year: int | None = None,
    bulk: bool = False,
) -> None:
    configure_logging()
    settings = get_settings()
    if limit is None:
        limit = settings.cited_works_nightly_limit or None
    elif limit == 0:
        limit = None
    engine = create_async_engine(settings.database_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    stats: dict[str, Any] = {}
    lock = await cited_works.acquire_run_lock(engine)
    if lock is None:
        await engine.dispose()
        raise SystemExit(
            "cited_works: another run holds the cited-works run lock "
            f"(pg_try_advisory_lock, key {cited_works.RUN_LOCK_KEY}); exiting "
            "without fetching, so the two runs cannot overlap."
        )
    try:
        async with maker() as session:
            inst = await resolve_institution(session, institution)
            stop = _stop_flag()
            if reproject:
                # Projections from the stored payloads, then the facts
                # table, then stop: no OpenAlex client is ever built, so
                # the run makes no API calls.
                stats["reproject"] = await _named_step(
                    "reproject", lambda: cited_works.reproject(session)
                )
                stats["project"] = await _named_step(
                    "project", lambda: cited_works.project(session, inst)
                )
            else:
                if step is None or step == "seed":
                    stats["seed"] = await _named_step(
                        "seed",
                        lambda: cited_works.seed(session, inst, settings.cited_works_from_year),
                    )
                    await session.commit()
                if step in (None, "references", "jats-refs", "cited", "publishers"):
                    async with _client() as client:
                        if step in (None, "references"):
                            stats["references"] = await _named_step(
                                "references",
                                lambda: cited_works.references(
                                    session, inst, client, stop=stop, citing_year=citing_year
                                ),
                            )
                        if step in (None, "jats-refs"):
                            async with _europepmc_client() as europepmc:
                                stats["jats-refs"] = await _named_step(
                                    "jats-refs",
                                    lambda: cited_references_jats.references(
                                        session, inst, europepmc, client, stop=stop
                                    ),
                                )
                            await session.commit()
                        if step in (None, "cited"):
                            stats["cited"] = await _named_step(
                                "cited",
                                lambda: cited_works.cited(
                                    session,
                                    client,
                                    stats,
                                    limit,
                                    inst,
                                    stop=stop,
                                    bulk=bulk,
                                    citing_year=citing_year,
                                ),
                            )
                        if step in (None, "publishers"):
                            stats["publishers"] = await _named_step(
                                "publishers", lambda: cited_works.publishers(session, client, stats)
                            )
                # The publishers step ends with the projection, like the
                # plan says; --project-only runs it alone.
                if step is None or step in ("project", "publishers"):
                    stats["project"] = await _named_step(
                        "project", lambda: cited_works.project(session, inst)
                    )
    finally:
        await cited_works.release_run_lock(lock)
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
        help="run one step only (default: all six in order)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="max cited works fetched this run (default: the nightly cap; 0 lifts it)",
    )
    parser.add_argument(
        "--no-limit",
        action="store_true",
        help="fetch every due cited work, ignoring the nightly cap",
    )
    parser.add_argument(
        "--citing-year",
        type=int,
        default=None,
        help="only the citing works of this year and the works they cite (a backfill in phases)",
    )
    parser.add_argument(
        "--bulk",
        action="store_true",
        help="cited step: one list request per 100 ids ($0.0001 each) instead of singleton GETs",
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
    if args.no_limit:
        args.limit = 0

    asyncio.run(
        main(args.institution, args.step, args.limit, args.reproject, args.citing_year, args.bulk)
    )
