"""Scimagojr SJR + quartile ingest (per-year CSV export).

scimagojr.com sits behind a browser challenge for plain HTTP clients, so
this harvester reads the export from the landing dir: `fetch_step.py` in
the repo (or a manual download of journalrank.php?out=xls&year=<y>) puts
the file at landing/scimagojr/export_<year>.csv. Everything downstream
works from that landed copy.

The exports are parsed once and indexed by ISSN; journals are then matched
in batches through issn_map (every variant ISSN of a journal). A full run
matches every journal. A follow run (harvest/follow.py) matches only the
journals stamped since the last run, so the bootstrap can attach
quartiles while the journals sweep is still landing pages.
"""

import csv
import io
import logging
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..ingest import IngestSession
from ..models import IssnMap, Journal, ScimagojrMetric
from .common import issn_checksum_ok, normalize_issn, require_headers
from .denorm import refresh_quartiles
from .follow import follow_batches, journals_write_lock, latest_seq, set_watermark, watermark

logger = logging.getLogger(__name__)

SOURCE = "scimagojr"
ENTITY_TYPE = "export"
#: Watermark key (harvest/follow.py); the bootstrap step of the same name.
FOLLOW_STEP = "scimagojr"
#: Journals matched per transaction.
BATCH = 5_000

# The export is semicolon-separated, latin-1 encoded, with a 2-line preamble.
QUARTILES = frozenset({"Q1", "Q2", "Q3", "Q4"})

COLUMNS = {
    "Rank": "rank",
    "Sourceid": "sourceid",
    "Title": "title",
    "Issn": "issn",
    "SJR": "sjr",
    "SJR Best Quartile": "quartile",
    "H index": "h_index",
}

#: ISSN -> [(year, metric values)] over every loaded export.
ExportIndex = dict[str, list[tuple[int, dict[str, Any]]]]


def parse_export(data: bytes) -> list[dict[str, str]]:
    """Parse a scimagojr yearly export into row dicts (verbatim strings)."""
    text = data.decode("latin-1", errors="replace")
    reader = csv.reader(io.StringIO(text), delimiter=";", quotechar='"')
    rows = []
    header = None
    for values in reader:
        if not values or not any(v.strip() for v in values):
            continue
        if header is None:
            if values[0].strip() != "Rank":
                continue  # preamble lines
            header = [h.strip() for h in values]
            continue
        values = [v.strip() for v in values]
        if len(values) < len(header):
            values += [""] * (len(header) - len(values))
        rows.append(dict(zip(header, values, strict=False)))
    require_headers(rows, set(COLUMNS), "scimagojr export")
    return rows


def issn_candidates(raw: str) -> list[str]:
    """The export sometimes lists several ISSNs in one cell. Checksum-bad
    ones are dropped: they can never resolve to a journal row."""
    return [
        i
        for i in (normalize_issn(part) for part in re.split(r"[^0-9Xx]+", raw or ""))
        if i and issn_checksum_ok(i)
    ]


def metric_values(row: dict[str, str]) -> dict[str, Any]:
    """scimagojr_metrics columns of one export row; raises on a bad number."""
    sjr = float(row.get("SJR", "").replace(",", ".")) if row.get("SJR") else None
    h_index = int(row["H index"]) if row.get("H index", "").isdigit() else None
    # Scimago writes "-" for a listed title without a quartile.
    quartile = row.get("SJR Best Quartile") or None
    return {
        "sjr": sjr,
        "best_quartile": quartile if quartile in QUARTILES else None,
        "h_index": h_index,
        "extras": {k: v for k, v in row.items() if k not in COLUMNS},
    }


def build_index(exports: dict[int, list[dict[str, str]]]) -> tuple[ExportIndex, list[dict]]:
    """(ISSN index, parse failures) over the parsed yearly exports."""
    index: ExportIndex = defaultdict(list)
    failures: list[dict] = []
    for year, rows in exports.items():
        for row in rows:
            try:
                values = metric_values(row)
            except ValueError as exc:  # per-record isolation
                failures.append({"source_pk": row.get("Sourceid"), "reason": str(exc)[:200]})
                continue
            for issn in issn_candidates(row.get("Issn", "")):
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
) -> dict[str, Any]:
    """Load the yearly exports from the landing dir and match journals:
    every journal (full run) or only those stamped since the last run
    (follow=True, up to stamp `upto`)."""
    exports: dict[int, list[dict[str, str]]] = {}
    files: dict[int, bytes] = {}
    for year in years:
        path = landing_dir / SOURCE / f"export_{year}.csv"
        if path.exists():
            files[year] = path.read_bytes()
            exports[year] = parse_export(files[year])
    if not exports:
        return {"status": "missing_file", "years": years}

    ingest = IngestSession(session)
    mode = "follow" if follow else "full"
    await ingest.start_run(SOURCE, ENTITY_TYPE, mode, {"years": sorted(exports)})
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
    stats = await ingest.finish_run(
        "completed",
        {"rows": sum(len(r) for r in exports.values()), "parse_failures": len(failures), **totals},
    )
    await session.commit()
    logger.info("scimagojr %s run over %s: %s", mode, sorted(exports), dict(totals))
    return {"status": "ok", "mode": mode, **stats}
