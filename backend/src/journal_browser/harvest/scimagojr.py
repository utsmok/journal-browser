"""Scimagojr SJR + quartile ingest (per-year CSV export).

scimagojr.com answers scripts with a bot challenge, so the yearly exports
are a manual download; the procedure for a new year is in DEPLOYMENT.md
under "Manual and repair jobs". Everything downstream works from the
landed copy at landing/scimagojr/export_<year>.csv; the parsing and the
format checks (including the year-in-file-name check) live in
``websources.scimago``.

The exports are parsed once and indexed by ISSN; journals are then matched
in batches through issn_map (every variant ISSN of a journal). A full run
matches every journal. A follow run (harvest/follow.py) matches only the
journals stamped since the last run, so the bootstrap can attach
quartiles while the journals sweep is still landing pages.
"""

import logging
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from websources.scimago import ScimagoRow, issn_candidates, metric_values, parse_export

from ..ingest import IngestSession
from ..models import IssnMap, Journal, ScimagojrMetric
from .common import check_drop_guard, run_harvest
from .denorm import refresh_quartiles
from .follow import follow_batches, journals_write_lock, latest_seq, set_watermark, watermark

logger = logging.getLogger(__name__)

SOURCE = "scimagojr"
ENTITY_TYPE = "export"
#: Watermark key (harvest/follow.py); the bootstrap step of the same name.
FOLLOW_STEP = "scimagojr"
#: Journals matched per transaction.
BATCH = 5_000

#: ISSN -> [(year, metric values)] over every loaded export.
ExportIndex = dict[str, list[tuple[int, dict[str, Any]]]]

# Re-exports: the parser moved to websources.scimago (web-sources plan 6.5)
# and older callers still import these names from here.
__all__ = ["SOURCE", "ingest_exports", "issn_candidates", "metric_values", "parse_export"]


def build_index(exports: dict[int, list[ScimagoRow]]) -> tuple[ExportIndex, list[dict]]:
    """(ISSN index, parse failures) over the parsed yearly exports."""
    index: ExportIndex = defaultdict(list)
    failures: list[dict] = []
    for year, rows in exports.items():
        for row in rows:
            try:
                values = metric_values(row).to_dict()
            except ValueError as exc:  # per-record isolation
                failures.append({"source_pk": row.sourceid or None, "reason": str(exc)[:200]})
                continue
            for issn in issn_candidates(row.issn):
                index[issn].append((year, values))
    return index, failures


async def store_matches(
    session: AsyncSession, index: ExportIndex, issn_ls: list[str]
) -> Counter[str]:
    """Upsert the metrics of `issn_ls` and flag them in_scimago.

    Matches through issn_map, so any variant ISSN of a journal finds its
    export row. UPDATE-only on journals: a scimago-only ISSN never mints a
    title-less ghost journal (decisions.md #12)."""
    variants = (
        await session.execute(
            select(IssnMap.issn, IssnMap.issn_l).where(IssnMap.issn_l.in_(issn_ls))
        )
    ).all()
    metrics: dict[tuple[str, int], dict[str, Any]] = {}
    for issn, issn_l in [*variants, *((i, i) for i in issn_ls)]:
        for year, values in index.get(issn, ()):
            metrics[(issn_l, year)] = values
    if not metrics:
        return Counter(journals=len(issn_ls))
    rows = [{"issn_l": il, "year": y, **v} for (il, y), v in sorted(metrics.items())]
    await journals_write_lock(session)
    for at in range(0, len(rows), 1_000):
        stmt = pg_insert(ScimagojrMetric).values(rows[at : at + 1_000])
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["issn_l", "year"],
                set_={k: stmt.excluded[k] for k in ("sjr", "best_quartile", "h_index", "extras")},
            )
        )
    flagged = sorted({il for il, _ in metrics})
    await session.execute(
        update(Journal)
        .where(Journal.issn_l.in_(flagged), Journal.in_scimago.is_not(True))
        .values(in_scimago=True)
    )
    # The batch's quartiles now, under the lock it already holds; the full
    # run's table-wide refresh also clears journals that left the exports.
    await refresh_quartiles(session, flagged)
    return Counter(journals=len(issn_ls), metrics_upserted=len(rows), journals_matched=len(flagged))


async def ingest_exports(
    session: AsyncSession,
    years: list[int],
    landing_dir: Path,
    follow: bool = False,
    upto: int | None = None,
    allow_drop: bool = False,
) -> dict[str, Any]:
    """Load the yearly exports from the landing dir and match journals:
    every journal (full run) or only those stamped since the last run
    (follow=True, up to stamp `upto`).

    ``allow_drop`` accepts a run whose per-year row counts fell more than
    30 percent below the last full run (the drop guard, run_harvest;
    web-sources plan 4.3)."""
    exports: dict[int, list[ScimagoRow]] = {}
    files: dict[int, bytes] = {}
    for year in years:
        path = landing_dir / SOURCE / f"export_{year}.csv"
        if path.exists():
            files[year] = path.read_bytes()
            exports[year] = parse_export(files[year], year)
    if not exports:
        return {"status": "missing_file", "years": years}

    year_counts = {f"rows_{year}": len(rows) for year, rows in sorted(exports.items())}
    total_rows = sum(year_counts.values())
    guard_keys = [*year_counts, "rows"]
    guard_stats = {**year_counts, "rows": total_rows}

    async def body(ingest: IngestSession) -> dict[str, Any]:
        await check_drop_guard(
            session,
            ingest,
            source=SOURCE,
            entity_type=ENTITY_TYPE,
            institution_id=None,
            keys=guard_keys,
            stats=guard_stats,
            allow_drop=allow_drop,
        )
        for year, data in files.items():
            await ingest.ingest_record(
                str(year), {"filename": f"export_{year}.csv", "bytes_sha_head": data[:64].hex()}
            )
        index, failures = build_index(exports)
        for failure in failures:
            await ingest.record_parse_failure(failure)
        await ingest.commit()

        totals: Counter[str] = Counter()
        if follow:
            async for batch in follow_batches(session, FOLLOW_STEP, [Journal.issn_l], BATCH, upto):
                totals += await store_matches(session, index, [r.issn_l for r in batch])
        else:
            high = await latest_seq(session)
            after = ""
            while True:
                issn_ls = list(
                    (
                        await session.execute(
                            select(Journal.issn_l)
                            .where(Journal.issn_l > after)
                            .order_by(Journal.issn_l)
                            .limit(BATCH)
                        )
                    ).scalars()
                )
                if not issn_ls:
                    break
                totals += await store_matches(session, index, issn_ls)
                await session.commit()
                after = issn_ls[-1]
            if high > await watermark(session, FOLLOW_STEP):
                await set_watermark(session, FOLLOW_STEP, high)
        if not follow:
            await refresh_quartiles(session)
        logger.info("scimagojr %s run over %s: %s", mode, sorted(exports), dict(totals))
        return {
            "mode": mode,
            "rows": total_rows,
            "parse_failures": len(failures),
            # Drop-guard counts (web-sources plan 4.3): the rows per loaded year.
            **year_counts,
            **totals,
        }

    mode = "follow" if follow else "full"
    return await run_harvest(
        SOURCE,
        ENTITY_TYPE,
        mode,
        {"years": sorted(exports)},
        body,
        session,
        drop_guard_keys=guard_keys,
        allow_drop=allow_drop,
    )
