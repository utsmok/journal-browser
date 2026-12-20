"""Monthly JCT /calculate prefill -> jct_calculations (JB-15 part 2).

uv run python jobs/harvest_jct_calculate.py                   # default funders, all institutions
uv run python jobs/harvest_jct_calculate.py --institution ut  # by code
uv run python jobs/harvest_jct_calculate.py --limit 50        # sample run
uv run python jobs/harvest_jct_calculate.py --ttl-days 0      # refetch everything

Fetches, through bibliofabric's JctClient.calculate(), the Journal
Checker Tool's own compliance answer for every published-in journal
(journal_flags.works_count > 0, the same universe compute_compliance
uses) per institution and funder, and stores the raw answer JSON in
jct_calculations keyed by (issn_l, jct funder id, ror) as sent. Rows
older than --ttl-days or missing are refetched, oldest first, so a
--limit sample resumes where it stopped. The default funders are the
prefill pair (459 NWO, 763 European Commission [Horizon Europe]);
--funder repeats for others. The client paces itself at one request per
second, so the full pass over ~7,400 journals and 2 funders takes about
4 hours. A run lock makes a second run exit at once. After the sweep
the run cross-checks every stored answer against OJB's local engine and
writes the disagreement report to the landing directory.

Idempotent.
"""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from bibliofabric.jct import JctClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from journal_browser.config import get_settings
from journal_browser.harvest import cited_works
from journal_browser.harvest.common import resolve_institution
from journal_browser.ingest import IngestSession
from journal_browser.queries import get_active_institutions
from journal_browser.services.compliance import load_compliance_inputs
from journal_browser.services.jct_calculate import (
    PREFILL_FUNDER_IDS,
    RUN_LOCK_KEY,
    compare_with_local,
    prefill_calculations,
)


async def main(
    code: str | None,
    limit: int | None,
    ttl_days: int,
    funders: tuple[int, ...],
    report: Path | None,
) -> None:
    engine = create_async_engine(get_settings().database_url)
    lock = await cited_works.acquire_run_lock(engine, RUN_LOCK_KEY)
    if lock is None:
        await engine.dispose()
        # Not an error: a run is already sweeping; its rows cover this one.
        print(f"jct_calculate: another run holds lock {RUN_LOCK_KEY}; skipping")
        return
    try:
        maker = async_sessionmaker(engine, expire_on_commit=False)
        async with maker() as session:
            if code:
                institutions = [await resolve_institution(session, code)]
            else:
                institutions = await get_active_institutions(session)
            sweep: dict[str, object] = {}
            async with JctClient(mailto=get_settings().contact_email) as client:
                for institution in institutions:
                    inst_key = institution.code or str(institution.id)
                    inputs = await load_compliance_inputs(
                        session, institution.id, only_inst_works=True
                    )
                    ingest = IngestSession(session)
                    await ingest.start_run(
                        "jct",
                        "calculate",
                        "prefill",
                        {"funders": list(funders), "ttl_days": ttl_days, "limit": limit},
                        institution.id,
                    )
                    try:
                        stats = await prefill_calculations(
                            session,
                            institution,
                            client,
                            funder_ids=funders,
                            ttl_days=ttl_days,
                            limit=limit,
                        )
                        crosscheck = await compare_with_local(session, institution, funders, inputs)
                    except Exception as exc:
                        await ingest.finish_run("failed", {"error": str(exc)[:200]})
                        await session.commit()
                        raise
                    final = await ingest.finish_run("completed", dict(stats))
                    await session.commit()
                    sweep[inst_key] = {
                        **final,
                        "crosscheck": {k: v for k, v in crosscheck.items() if k != "disagreements"},
                    }
                    await _write_report(report, inst_key, crosscheck)
    finally:
        await cited_works.release_run_lock(lock, RUN_LOCK_KEY)
        await engine.dispose()
    print(json.dumps(sweep, indent=1, default=str))


async def _write_report(path: Path | None, inst_key: str, crosscheck: dict) -> None:
    out = path or (
        Path(get_settings().landing_dir)
        / "reports"
        / "jct-crosscheck"
        / f"{datetime.now(UTC):%Y-%m-%d}"
        / f"{inst_key}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(crosscheck, indent=1, default=str))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default=None, help="institution code (default: all)")
    parser.add_argument(
        "--limit", type=int, default=0, help="journals per institution this run (0: every due)"
    )
    parser.add_argument("--ttl-days", type=int, default=35, help="answer freshness window")
    parser.add_argument(
        "--funder",
        type=int,
        action="append",
        dest="funders",
        help="jisc funder id to prefill (repeatable; default: 459 763)",
    )
    parser.add_argument(
        "--report", type=Path, default=None, help="cross-check report path (default: under landing)"
    )
    args = parser.parse_args()
    asyncio.run(
        main(
            args.institution,
            args.limit or None,
            args.ttl_days,
            tuple(args.funders) if args.funders else PREFILL_FUNDER_IDS,
            args.report,
        )
    )
