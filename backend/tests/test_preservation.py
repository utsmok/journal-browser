"""The Portico holdings parser (fixture workbook, no network) and the
journal_archives rebuild: DOAJ normalization, the Crossref payload
aggregation, and the Portico content-set merge."""

import io
from pathlib import Path

import openpyxl
import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.harvest.preservation import (
    IngestSession,
    merge_portico_rows,
    normalize_doaj_persistence,
    portico_entries,
    rebuild_preservation,
)
from journal_browser.models import HarvestRun, IssnMap, Journal, JournalArchive, SourceRecord
from websources.portico import SourceChangedError, parse_holdings, year_span

FIXTURE = (
    Path(__file__).resolve().parent / "fixtures" / "websources" / "portico" / "e-journals.xlsx"
)

# Fixture rows this test reads by ISSN.
QUEUED_E_ISSN = "2455-4707"  # queued, '-', print ISSN N/A
DUP_PRINT_ISSN = "1674-0068"  # two content-set rows: 2006-2026 + 2011-2012


def _rows() -> list:
    return parse_holdings(FIXTURE.read_bytes())


def test_parse_reads_the_details_sheet():
    rows = _rows()
    assert len(rows) == 30
    queued = next(r for r in rows if QUEUED_E_ISSN in (r.print_issn, r.e_issn))
    assert queued.print_issn is None  # the file's N/A placeholder
    assert queued.e_issn == QUEUED_E_ISSN
    assert queued.status == "queued"
    assert queued.years == "-"
    dupes = [r for r in rows if r.print_issn == DUP_PRINT_ISSN]
    assert len(dupes) == 2


def test_year_span_reduces_the_years_cell():
    assert year_span("2014-2026") == (2014, 2026)
    assert year_span("2024/2026") == (2024, 2026)
    assert year_span("-") is None
    assert year_span(None) is None


def test_parse_rejects_a_workbook_without_the_read_columns():
    wb = openpyxl.Workbook()
    wb.active.append(["Publisher", "Title", "Print ISSN"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(SourceChangedError):
        parse_holdings(buf.getvalue())


def test_doaj_persistence_values_become_archive_names():
    # DOAJ packs several national libraries into one ';'-joined cell.
    assert normalize_doaj_persistence(["CLOCKSS", "PKP PN"]) == ["CLOCKSS", "PKP PN"]
    assert normalize_doaj_persistence(["British Library; Koninklijke Bibliotheek"]) == [
        "British Library",
        "Koninklijke Bibliotheek",
    ]
    assert normalize_doaj_persistence(["pubmed central"]) == ["PMC"]
    assert normalize_doaj_persistence(["e-library"]) == ["e-library"]
    assert normalize_doaj_persistence(None) == []


def test_portico_rows_of_one_journal_merge():
    rows = _rows()
    dupes = [r for r in rows if r.print_issn == DUP_PRINT_ISSN]
    merged = merge_portico_rows(dupes)
    # preserved beats queued (not applicable here), widest span wins, and
    # two different Years texts become the composed span.
    assert merged["status"] == "preserved"
    assert merged["first_year"] == 2006
    assert merged["last_year"] == 2026
    assert merged["years_text"] == "2006-2026"
    # A single row keeps its raw Years text; a queued row has no span.
    queued = next(r for r in rows if r.e_issn == QUEUED_E_ISSN)
    single = merge_portico_rows([queued])
    assert single["status"] == "queued"
    assert single["years_text"] == "-"
    assert single["first_year"] is None


@requires_db
async def test_rebuild_merges_the_three_sources(db):
    j1 = journal_factory(
        QUEUED_E_ISSN, doaj_persistence=["British Library; Koninklijke Bibliotheek"]
    )
    j2 = journal_factory(DUP_PRINT_ISSN)
    db.add_all([j1, j2])
    db.add_all(
        [
            IssnMap(issn=QUEUED_E_ISSN, issn_l=QUEUED_E_ISSN, source="test"),
            IssnMap(issn=DUP_PRINT_ISSN, issn_l=DUP_PRINT_ISSN, source="test"),
            IssnMap(issn="2327-2244", issn_l=DUP_PRINT_ISSN, source="test"),
        ]
    )
    run = HarvestRun(source="crossref", entity_type="work", config_fingerprint="t")
    db.add(run)
    await db.flush()
    # Two works of the queued journal name CLOCKSS and Portico; one names
    # a journal we do not track, which must not resolve.
    db.add_all(
        [
            SourceRecord(
                source="crossref",
                entity_type="work",
                source_pk=f"10.1/{i}",
                payload={
                    "issn": [QUEUED_E_ISSN],
                    "archive": ["CLOCKSS", "Portico"],
                    "issued": {"date_parts": [[year, 1, 1]]},
                },
                content_hash=f"h{i}",
                harvest_run_id=run.id,
            )
            for i, year in ((1, 2019), (2, 2021))
        ]
    )
    db.add(
        SourceRecord(
            source="crossref",
            entity_type="work",
            source_pk="10.1/foreign",
            payload={
                "issn": ["9999-9999"],
                "archive": ["CLOCKSS"],
                "issued": {"date_parts": [[2010, 1, 1]]},
            },
            content_hash="h3",
            harvest_run_id=run.id,
        )
    )
    await db.commit()

    journals = set(await db.scalars(select(Journal.issn_l)))
    issn_map = {r.issn: r.issn_l for r in await db.execute(select(IssnMap.issn, IssnMap.issn_l))}
    entries = portico_entries(_rows(), journals, issn_map)
    stats = await rebuild_preservation(db, IngestSession(db), portico_entries=entries)
    await db.commit()

    rows = {(r.issn_l, r.archive, r.source): r for r in await db.scalars(select(JournalArchive))}
    # Portico: the queued journal, no year span; the duplicated print ISSN
    # merged into one statement.
    queued = rows[(QUEUED_E_ISSN, "Portico", "portico")]
    assert queued.status == "queued"
    assert queued.first_year is None
    assert queued.years_text == "-"
    dup = rows[(DUP_PRINT_ISSN, "Portico", "portico")]
    assert (dup.first_year, dup.last_year) == (2006, 2026)
    assert dup.source_url == "https://portico.org/coverage/titles"
    # DOAJ: the ';'-joined cell is two archive rows.
    assert (QUEUED_E_ISSN, "British Library", "doaj") in rows
    assert (QUEUED_E_ISSN, "Koninklijke Bibliotheek", "doaj") in rows
    # Crossref: the year span of the works naming the archive.
    clockss = rows[(QUEUED_E_ISSN, "CLOCKSS", "crossref")]
    assert (clockss.first_year, clockss.last_year) == (2019, 2021)
    assert rows[(QUEUED_E_ISSN, "Portico", "crossref")] is not None
    # The untracked ISSN did not resolve.
    assert len(rows) == 6
    assert stats["rows"] == 6


@requires_db
async def test_skip_portico_leaves_portico_rows_alone(db):
    j = journal_factory(QUEUED_E_ISSN)
    db.add(j)
    db.add(IssnMap(issn=QUEUED_E_ISSN, issn_l=QUEUED_E_ISSN, source="test"))
    await db.commit()

    entries = [
        {
            "issn_l": QUEUED_E_ISSN,
            "archive": "Portico",
            "source": "portico",
            "status": "preserved",
            "years_text": "2016-2026",
            "first_year": 2016,
            "last_year": 2026,
            "source_url": "https://portico.org/coverage/titles",
        }
    ]
    await rebuild_preservation(db, IngestSession(db), portico_entries=entries)
    await db.commit()

    # A --skip-portico run rebuilds the other sources and keeps Portico.
    stats = await rebuild_preservation(db, IngestSession(db), skip_portico=True)
    await db.commit()
    assert "portico_rows" not in stats  # skipped, not counted
    remaining = await db.scalars(select(JournalArchive))
    assert [(r.archive, r.source) for r in remaining] == [("Portico", "portico")]
