"""Scimago loader tests: the tracked exports parse exactly as the pre-move
parser did, a file named for a year its header does not cover is rejected,
and the drop-guard keys land in the run stats (web-sources plan 6.5).

The tracked exports are the fixtures: backend/data/scimagojr/
export_<year>.csv.gz. Nothing here touches the network.
"""

import csv
import gzip
import io
import json
import sys
from pathlib import Path

import pytest

from websources.core import SourceChangedError
from websources.scimago import issn_candidates, metric_values, parse_export

sys.path.append(str(Path(__file__).resolve().parent.parent))  # tests/: flat modules import conftest
from conftest import requires_db

DATA = Path(__file__).resolve().parent.parent.parent / "data" / "scimagojr"
EXPECTED = json.loads(
    (
        Path(__file__).resolve().parent.parent
        / "fixtures"
        / "websources"
        / "scimago"
        / "expected.json"
    ).read_text()
)

YEARS = (2022, 2023, 2024)


def _export(year: int) -> bytes:
    return gzip.decompress((DATA / f"export_{year}.csv.gz").read_bytes())


# ── the pre-move parser, kept verbatim for the parity test ──


def _require_headers_old(rows, required, source):
    if not rows:
        raise AssertionError(f"{source}: payload has no rows")
    missing = required - rows[0].keys()
    if missing:
        raise AssertionError(f"{source}: missing columns {sorted(missing)}")


_OLD_COLUMNS = {
    "Rank": "rank",
    "Sourceid": "sourceid",
    "Title": "title",
    "Issn": "issn",
    "SJR": "sjr",
    "SJR Best Quartile": "quartile",
    "H index": "h_index",
}


def _parse_export_old(data: bytes) -> list[dict[str, str]]:
    text = data.decode("latin-1", errors="replace")
    reader = csv.reader(io.StringIO(text), delimiter=";", quotechar='"')
    rows = []
    header = None
    for values in reader:
        if not values or not any(v.strip() for v in values):
            continue
        if header is None:
            if values[0].strip() != "Rank":
                continue
            header = [h.strip() for h in values]
            continue
        values = [v.strip() for v in values]
        if len(values) < len(header):
            values += [""] * (len(header) - len(values))
        rows.append(dict(zip(header, values, strict=False)))
    _require_headers_old(rows, set(_OLD_COLUMNS), "scimagojr export")
    return rows


# ── loader tests on the three tracked exports (parity, plan 6.5) ──


@pytest.mark.parametrize("year", YEARS)
def test_tracked_export_matches_pre_move_output(year):
    """The moved parser returns the exact rows the pre-move parser returned
    on the same bytes, and the counts match the reference run."""
    rows = parse_export(_export(year), year)
    assert [r.raw for r in rows] == _parse_export_old(_export(year))
    assert len(rows) == EXPECTED[str(year)]["rows"]


@pytest.mark.parametrize("year", YEARS)
def test_tracked_export_header_and_first_row(year):
    rows = parse_export(_export(year), year)
    assert sorted(rows[0].raw) == EXPECTED[str(year)]["header"]
    assert f"Total Docs. ({year})" in rows[0].raw
    assert rows[0].raw == EXPECTED[str(year)]["first_row"]


# ── wrong-year and malformed files are rejected ──


def test_wrong_year_in_filename_rejected():
    with pytest.raises(SourceChangedError, match=r"Total Docs\. \(2025\)"):
        parse_export(_export(2024), 2025)


def test_missing_required_column_rejected():
    body = "Rank;Sourceid;Title;Issn;SJR;SJR Best Quartile\n1;100;A;0000-0000;0.1;Q1\n"
    with pytest.raises(SourceChangedError, match="missing columns"):
        parse_export(body.encode("latin-1"), 2025)


def test_empty_payload_rejected():
    with pytest.raises(SourceChangedError, match="payload has no rows"):
        parse_export(b"Some preamble only\n", 2024)


def test_preamble_lines_are_skipped():
    header = "Rank;Sourceid;Title;Issn;SJR;SJR Best Quartile;H index;Total Docs. (2024)\n"
    row = "1;100;A Journal;0000-0001;0.1;Q1;10;50\n"
    rows = parse_export(("notice\n\n" + header + row).encode("latin-1"), 2024)
    assert len(rows) == 1 and rows[0].title == "A Journal"


# ── value parsing ──


def test_metric_values_handles_decimal_comma_dash_and_extras():
    row = {
        "Rank": "1",
        "Sourceid": "100",
        "Title": "A Journal",
        "Issn": "0000-0001",
        "SJR": "1,234",
        "SJR Best Quartile": "-",
        "H index": "42",
        "Total Docs. (2024)": "50",
    }
    values = metric_values(row)
    assert values.sjr == 1.234
    assert values.best_quartile is None
    assert values.h_index == 42
    assert values.extras == {"Total Docs. (2024)": "50"}


def test_metric_values_rejects_a_bad_number():
    with pytest.raises(ValueError):
        metric_values({"SJR": "not-a-number", "H index": "", "SJR Best Quartile": ""})


def test_issn_candidates_splits_and_drops_bad_checksums():
    # The export lists bare 8-digit ISSNs separated by ", ". 0378-5955 is
    # the standard check-digit example; the second candidate fails the
    # checksum and is dropped.
    assert issn_candidates("03785955, 03785956") == ["0378-5955"]
    assert issn_candidates("") == []


# ── the drop-guard wiring (web-sources plan 4.3) ──


def _mini_export(year: int, rows: int) -> bytes:
    header = f"Rank;Sourceid;Title;Issn;SJR;SJR Best Quartile;H index;Total Docs. ({year})\n"
    body = "".join(f"{n};{n};T{n};0378-595{n % 10};0,{n};Q1;{n};{n}\n" for n in range(1, rows + 1))
    return (header + body).encode("latin-1")


@requires_db
async def test_drop_guard_fires_on_a_shrinking_year(db, tmp_path):
    from journal_browser.harvest.common import HarvestDataError
    from journal_browser.harvest.scimagojr import ingest_exports

    (tmp_path / "scimagojr").mkdir()
    (tmp_path / "scimagojr" / "export_2099.csv").write_bytes(_mini_export(2099, 10))
    final = await ingest_exports(db, [2099], tmp_path)
    assert final["rows_2099"] == 10  # first run: the guard has no reference yet

    (tmp_path / "scimagojr" / "export_2099.csv").write_bytes(_mini_export(2099, 4))
    with pytest.raises(HarvestDataError, match=r"rows_2099 fell from 10 to 4"):
        await ingest_exports(db, [2099], tmp_path)

    final = await ingest_exports(db, [2099], tmp_path, allow_drop=True)
    assert final["rows_2099"] == 4


@requires_db
async def test_drop_guard_rolls_back_before_mutating_metrics(db, tmp_path):
    """Pre-mutation drop guard rejects shrinking export without touching
    existing ScimagojrMetric rows for that year."""
    from sqlalchemy import func, select

    from journal_browser.harvest.common import HarvestDataError
    from journal_browser.harvest.scimagojr import ingest_exports
    from journal_browser.models import ScimagojrMetric

    (tmp_path / "scimagojr").mkdir()
    (tmp_path / "scimagojr" / "export_2098.csv").write_bytes(_mini_export(2098, 10))
    await ingest_exports(db, [2098], tmp_path)
    before = await db.scalar(
        select(func.count()).select_from(ScimagojrMetric).where(ScimagojrMetric.year == 2098)
    )
    (tmp_path / "scimagojr" / "export_2098.csv").write_bytes(_mini_export(2098, 2))
    with pytest.raises(HarvestDataError, match=r"rows_2098 fell from 10 to 2"):
        await ingest_exports(db, [2098], tmp_path)
    after = await db.scalar(
        select(func.count()).select_from(ScimagojrMetric).where(ScimagojrMetric.year == 2098)
    )
    assert after == before
