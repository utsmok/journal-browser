"""Scimago export parsing: bytes to row dicts, no network and no database.

The functions moved verbatim from ``harvest/scimagojr.py`` when the
``websources`` package was created. The export is a manual download
(journalrank.php answers scripts with a bot challenge); the procedure for
getting a new year is in DEPLOYMENT.md under "Manual and repair jobs".

A file that does not match its name fails the load:
:func:`parse_export` raises :class:`SourceChangedError` when the header
lacks a required column or the ``Total Docs. (<year>)`` column for the
year in the file name, so a file named for the wrong year is rejected
instead of mislabelling a year of metrics.
"""

import csv
import io
import re
from collections.abc import Mapping

from bibliofabric.ids import normalize_issn as _bf_normalize_issn

from ..core import SourceChangedError
from .models import ScimagoMetrics, ScimagoRow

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

_ISSN_RE = re.compile(r"\d{4}-\d{3}[\dX]")


def _normalize_issn(raw: str | None) -> str | None:
    """Normalize to XXXX-XXXX form; None when not ISSN-shaped (the same
    contract as harvest.common.normalize_issn, on bibliofabric.ids)."""
    if not raw:
        return None
    issn = _bf_normalize_issn(raw)
    return issn if _ISSN_RE.fullmatch(issn) else None


def _issn_checksum_ok(issn: str | None) -> bool:
    """Mod-11 ISSN check digit ('X' = 10); mirrors
    harvest.common.issn_checksum_ok (websources modules cannot import
    journal_browser)."""
    if not issn:
        return False
    core = issn.replace("-", "")
    if not re.fullmatch(r"\d{7}[\dX]", core):
        return False
    total = sum(int(d) * (8 - i) for i, d in enumerate(core[:7]))
    check = (11 - total % 11) % 11
    return core[7] == ("X" if check == 10 else str(check))


def parse_export(data: bytes, year: int) -> list[ScimagoRow]:
    """Parse a scimagojr yearly export into typed :class:`ScimagoRow` items.

    ``year`` is the year in the file name: the header must carry the
    ``Total Docs. (<year>)`` column, or the file was named for the wrong
    year and the load fails."""
    text = data.decode("latin-1", errors="replace")
    reader = csv.reader(io.StringIO(text), delimiter=";", quotechar='"')
    raw_rows: list[dict[str, str]] = []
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
        raw_rows.append(dict(zip(header, values, strict=False)))
    if header is None or not raw_rows:
        raise SourceChangedError("scimagojr export: payload has no rows")
    missing = set(COLUMNS) - set(header)
    if missing:
        raise SourceChangedError(f"scimagojr export: missing columns {sorted(missing)}")
    year_column = f"Total Docs. ({year})"
    if year_column not in header:
        raise SourceChangedError(
            f"scimagojr export: header has no {year_column!r} column; "
            "the file is not the export for the year in its name"
        )
    return [
        ScimagoRow(
            rank=r.get("Rank", ""),
            sourceid=r.get("Sourceid", ""),
            title=r.get("Title", ""),
            issn=r.get("Issn", ""),
            sjr=r.get("SJR", ""),
            quartile=r.get("SJR Best Quartile", ""),
            h_index=r.get("H index", ""),
            extras={k: v for k, v in r.items() if k not in COLUMNS},
            raw=r,
        )
        for r in raw_rows
    ]


def issn_candidates(raw: str) -> list[str]:
    """The export sometimes lists several ISSNs in one cell. Checksum-bad
    ones are dropped: they can never resolve to a journal row."""
    return [
        i
        for i in (_normalize_issn(part) for part in re.split(r"[^0-9Xx]+", raw or ""))
        if i and _issn_checksum_ok(i)
    ]


def metric_values(row: ScimagoRow | Mapping[str, str]) -> ScimagoMetrics:
    """scimagojr_metrics columns of one export row; raises on a bad number."""
    if isinstance(row, ScimagoRow):
        sjr_raw, h_raw, q_raw, extras = row.sjr, row.h_index, row.quartile, row.extras
    else:
        sjr_raw = row.get("SJR", "")
        h_raw = row.get("H index", "")
        q_raw = row.get("SJR Best Quartile", "")
        extras = {k: v for k, v in row.items() if k not in COLUMNS}
    sjr = float(sjr_raw.replace(",", ".")) if sjr_raw else None
    h_index = int(h_raw) if h_raw.isdigit() else None
    # Scimago writes "-" for a listed title without a quartile.
    quartile = q_raw or None
    return ScimagoMetrics(
        sjr=sjr,
        best_quartile=quartile if quartile in QUARTILES else None,
        h_index=h_index,
        extras=extras,
    )
