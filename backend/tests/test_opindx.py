"""The Opindx OJF harvest and its OpenAlex discrepancy pass.

harvest/opindx.py: the Zenodo CSV (utf-8-sig, backslash-N nulls) parses
into opindx_journals rows and the year replaces wholesale. The pass in
services/opindx_discrepancies.py fuses each Opindx row with the stored
OpenAlex payload and reports bibliocanon's conflicts and agreement
counts (valid-ISSN identities: 1234-5679 / 2345-6787)."""

import csv
import io
from datetime import UTC, datetime

import pytest

from conftest import journal_factory, requires_db
from journal_browser.harvest.opindx import _value, harvest_opindx, parse_row
from journal_browser.models import HarvestRun, OpindxJournal
from journal_browser.models import SourceRecord as LandedPayload
from journal_browser.schemas import OpindxDiscrepancyPageOut
from journal_browser.services.opindx_discrepancies import (
    build_page,
    opindx_discrepancies,
    store_page,
)

#: One valid ISSN-L and a second ISSN in its range.
ISSN_L = "1234-5679"
ISSN_2 = "2345-6787"

CSV_HEADER = [
    "openalex_id",
    "title",
    "publisher",
    "issns",
    "is_open_access",
    "score_year",
    "norwegian_level",
    "canonical_journal_key",
    "issn_l",
    "in_n",
    "ojf_raw",
    "ojf_filtered",
    "ojf_status_filtered",
    "maturity_status",
    "cites_per_doc_raw",
    "cites_per_doc_filtered",
]


def _csv_row(**over) -> dict[str, str]:
    row = {
        "openalex_id": "https://openalex.org/S1",
        "title": "Journal One opindx",
        "publisher": "Publisher X",
        "issns": f"{ISSN_L};{ISSN_2}",
        "is_open_access": "True",
        "score_year": "2024",
        "norwegian_level": "1",
        "canonical_journal_key": ISSN_L,
        "issn_l": ISSN_L,
        "in_n": "True",
        "ojf_raw": "\\N",
        "ojf_filtered": "1.42",
        "ojf_status_filtered": "defined",
        "maturity_status": "freeze_eligible",
        "cites_per_doc_raw": "2.5",
        "cites_per_doc_filtered": "2.4",
    }
    row.update(over)
    return row


def _csv_bytes(rows: list[dict[str, str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_HEADER)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return b"\xef\xbb\xbf" + buf.getvalue().encode("utf-8")


def _stub_client(data: bytes, record_id: int = 9001, version: str = "v5"):
    manifest = b'{"run": "data-2026-09-v5", "openalex_snapshot": "2026-09-23"}'

    class StubFile:
        def __init__(self, key):
            self.key = key

    class StubMetadata:
        def __init__(self):
            self.version = version

    class StubRecord:
        id = record_id

        def __init__(self):
            self.files = [StubFile("ojf5_scores_2024.csv"), StubFile("ojf5_manifest.json")]
            self.metadata = StubMetadata()

    class StubRecords:
        async def latest(self, concept_id):
            assert concept_id == 23599869
            return StubRecord()

        async def download_file(self, rid, key, dest):
            assert rid == record_id
            dest.write_bytes({"ojf5_scores_2024.csv": data, "ojf5_manifest.json": manifest}[key])
            return dest

    class StubClient:
        records = StubRecords()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

    return StubClient


def test_parse_row_types_and_nulls():
    values = parse_row(_csv_row(), "data-2026-09-v5", "")
    assert values is not None
    assert values["canonical_journal_key"] == ISSN_L
    # The CSV's year cell parses; harvest_opindx overrides it from the
    # file name so one download answers for exactly one year.
    assert values["score_year"] == 2024
    assert values["is_open_access"] is True and values["in_n"] is True
    assert values["ojf_raw"] is None and values["ojf_filtered"] == 1.42
    assert values["dataset_run"] == "data-2026-09-v5"
    assert "cites_per_doc_raw" not in values  # counter columns stay in the CSV


def test_value_null_markers_and_errors():
    assert _value("\\N", "int") is None and _value("", "float") is None
    assert _value("12.0", "int") == 12
    with pytest.raises(ValueError):
        _value("yes", "bool")


@requires_db
async def test_harvest_replaces_year(db, monkeypatch):
    monkeypatch.setattr(
        "journal_browser.harvest.opindx.ZenodoClient", _stub_client(_csv_bytes([_csv_row()]))
    )
    stats = await harvest_opindx(db)
    assert stats["rows_parsed"] == 1 and stats["rows_inserted"] == 1
    assert stats["csv_key"] == "ojf5_scores_2024.csv"
    row = (await db.scalars(__import__("sqlalchemy").select(OpindxJournal))).one()
    assert (row.score_year, row.canonical_journal_key) == (2024, ISSN_L)
    assert row.title == "Journal One opindx" and row.ojf_filtered == 1.42
    assert row.issn_l == ISSN_L and row.is_open_access is True
    assert (row.dataset_run, row.openalex_snapshot) == ("data-2026-09-v5", "2026-09-23")

    # A second run with a changed row replaces the year, not appends.
    monkeypatch.setattr(
        "journal_browser.harvest.opindx.ZenodoClient",
        _stub_client(_csv_bytes([_csv_row(title="Journal One renamed")])),
    )
    stats = await harvest_opindx(db)
    rows = (await db.scalars(__import__("sqlalchemy").select(OpindxJournal))).all()
    assert stats["rows_inserted"] == 1 and len(rows) == 1
    assert rows[0].title == "Journal One renamed"


async def _seed_for_discrepancies(db):
    run = HarvestRun(source="openalex", entity_type="sources", config_fingerprint="t")
    db.add(run)
    await db.flush()
    db.add(journal_factory(ISSN_L, title="Journal One OA", openalex_id="https://openalex.org/S1"))
    await db.flush()
    db.add(
        LandedPayload(
            source="openalex",
            entity_type="sources",
            source_pk="https://openalex.org/S1",
            payload={
                "id": "https://openalex.org/S1",
                "display_name": "Journal One OA",
                "issn_l": ISSN_L,
                "issn": [ISSN_L],
                "host_organization_name": "Publisher X",
                "is_oa": False,
            },
            harvested_at=datetime.now(UTC),
            content_hash="opindx-test",
            harvest_run_id=run.id,
        )
    )
    db.add(
        OpindxJournal(
            score_year=2024,
            canonical_journal_key=ISSN_L,
            openalex_id="https://openalex.org/S1",
            issn_l=ISSN_L,
            issns=ISSN_L,
            title="Journal One opindx",
            publisher="Publisher X",
            is_open_access=True,
            in_n=True,
            norwegian_level="1",
            ojf_raw=None,
            ojf_filtered=1.42,
            ojf_status_filtered="defined",
            maturity_status="freeze_eligible",
        )
    )
    await db.commit()


@requires_db
async def test_discrepancies_report_the_oa_conflict(db, client):
    await _seed_for_discrepancies(db)
    page = await store_page(db)
    # The admin endpoint serves the stored page.
    assert opindx_discrepancies() == page
    assert isinstance(page, OpindxDiscrepancyPageOut)
    assert page.score_year == 2024
    conflicts = [(i.field, sorted(i.dissent)) for i in page.items]
    assert ("open_access", ["opindx"]) in conflicts
    oa = next(i for i in page.items if i.field == "open_access")
    assert oa.values == {"openalex": False, "opindx": True}
    assert oa.canonical_journal_key == ISSN_L and oa.openalex_id == "https://openalex.org/S1"
    by_field = {(a.field, a.left, a.right): a for a in page.agreement}
    oa_pair = by_field[("open_access", "openalex", "opindx")]
    assert oa_pair.compared == 1 and oa_pair.conflicted == 1 and oa_pair.rate == 0.0
    name_pair = by_field[("name", "openalex", "opindx")]
    assert name_pair.minor == 1  # display names differ, a minor mismatch


@requires_db
async def test_discrepancies_empty_without_opindx_rows(db):
    page = await build_page(db)
    assert page.score_year == 0 and page.total == 0 and page.items == []
