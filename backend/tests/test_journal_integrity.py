"""Journal integrity signals: the two websource parsers, the DOAJ
principles fields, and the per-journal build (harvest/journal_integrity.py).

The fixture files stand in for the real downloads: the Hijacked Journal
Checker sheet export and a minimal DOAJ change-log workbook in the real
layout."""

import csv
import io
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.harvest.doaj import journal_fields
from journal_browser.harvest.journal_integrity import build_integrity, normalize_title
from journal_browser.models import (
    DoajWithdrawal,
    HarvestRun,
    HijackedJournalEntry,
    JournalIntegrity,
    OpenalexWork,
    OpenalexWorkAuthor,
    SourceRecord,
    WorkRetraction,
)
from websources.core import SourceChangedError
from websources.doaj_changelog.parse import parse_doaj_changelog
from websources.hijacked.parse import parse_hijacked_sheet

FIXTURES = Path(__file__).parent / "fixtures" / "websources"


def _rows(data: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))


def test_hijacked_sheet_parses_rows_and_normalizes_issns() -> None:
    entries = parse_hijacked_sheet((FIXTURES / "hijacked" / "hijacked.csv").read_bytes())
    assert [e.title for e in entries] == [
        "Academic Journal of Naval Medical University",
        "Journal of Fake Research (clone of Real Studies)",
        "clone with stray issn",  # titles are whitespace-stripped
    ]
    assert entries[0].issn == "2097-1338"
    assert entries[0].url == "https://www.ajnmu-20971338.com/"
    assert entries[1].issn == "1234-567X"  # normalized from 1234-5678
    assert entries[1].original_issn == "1234-5678"  # checksum-valid, kept
    assert entries[2].issn is None  # "abcd" is not ISSN-shaped
    # The title-less trailing row is dropped.
    assert all(e.title for e in entries)


def test_hijacked_sheet_fails_loudly_on_layout_change() -> None:
    rows = _rows((FIXTURES / "hijacked" / "hijacked.csv").read_bytes())
    rows[1][1] = "Renamed Column"
    moved = io.StringIO()
    csv.writer(moved).writerows(rows)
    with pytest.raises(SourceChangedError):
        parse_hijacked_sheet(moved.getvalue().encode())


def test_doaj_changelog_parses_both_date_shapes_and_skips_bad_rows() -> None:
    entries = parse_doaj_changelog((FIXTURES / "doaj_changelog" / "changelog.xlsx").read_bytes())
    # (issn, date, reason) of the parsable rows: a real spreadsheet date
    # and an Excel serial number; the bad-ISSN row is gone. The duplicate
    # journal appears twice because deduping is the loader's job.
    assert [(e.issn, e.withdrawn_on, e.reason) for e in entries] == [
        ("2222-3333", date(2026, 3, 1), "Website URL no longer works"),
        ("3333-444X", date(2023, 3, 15), "Ceased publishing"),
        ("2222-3333", date(2026, 3, 1), "Website URL no longer works"),
    ]


def test_doaj_changelog_fails_without_the_withdrawn_tab() -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    wb.active.title = "Added"
    buffer = io.BytesIO()
    wb.save(buffer)
    with pytest.raises(SourceChangedError):
        parse_doaj_changelog(buffer.getvalue())


def test_doaj_journal_fields_carries_the_principles_columns() -> None:
    row = {
        "Journal title": "Test Journal",
        "Journal ISSN (print version)": "1234-5679",
        "URL in DOAJ": "https://doaj.org/toc/1234-5679",
        "Journal waiver policy (for developing country authors etc)": "Waivers on request",
        "URL for the Editorial Board page": "https://example.com/board",
        "Journal plagiarism screening policy": "iThenticate",
        "Deposit policy directory": "DOAJ, Sherpa Romeo",
        "URL for journal's aims & scope": "",
    }
    fields = journal_fields(row)
    assert fields is not None
    assert fields["principles"] == {
        "waiver_policy": "Waivers on request",
        "editorial_board_url": "https://example.com/board",
        "plagiarism_policy": "iThenticate",
        "deposit_policy": "DOAJ, Sherpa Romeo",
        "record_url": "https://doaj.org/toc/1234-5679",
    }
    # Empty cells drop their keys; a row carrying only the DOAJ link keeps
    # just that (checksum-valid ISSNs are the row's match key).
    record_only = journal_fields(
        {
            "Journal title": "Test Journal",
            "Journal ISSN (print version)": "1234-5679",
            "URL in DOAJ": "https://doaj.org/toc/1234-5679",
        }
    )
    assert record_only is not None
    assert record_only["principles"] == {"record_url": "https://doaj.org/toc/1234-5679"}


def test_normalize_title_keeps_letters_and_digits_only() -> None:
    assert normalize_title("Journal of  Testing!") == "journaloftesting"


@requires_db
async def test_build_integrity_computes_the_signals(db, institution_factory):
    """One journal with works, a confirmed + an openalex-only retraction,
    a hyperprolific author, a hijacked match and a DOAJ withdrawal; a
    second journal with none of those gets no row."""
    inst = await institution_factory(code="ut")
    journal = journal_factory("1111-1111", title="Target Journal of Signals", issns=["1111-1112"])
    clean = journal_factory("9999-9999")
    db.add_all([journal, clean])
    await db.flush()

    run = HarvestRun(
        source="openalex",
        entity_type="authors",
        institution_id=inst.id,
        status="completed",
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()

    def work(w_id, year, doi=None):
        return OpenalexWork(
            institution_id=inst.id,
            w_id=w_id,
            doi_normalized=doi,
            year=year,
            venue_issn_l="1111-1111",
            authorships=[{"a": "A111"}],
        )

    w1 = work("W1", 2024, doi="10.1234/retracted")
    w2 = work("W2", 2024, doi="10.1234/correction")
    w3 = work("W3", 2025)
    db.add_all([w1, w2, w3])
    db.add_all(
        [
            WorkRetraction(
                doi="10.1234/retracted",
                openalex_is_retracted=True,
                crossref_is_retracted=True,
                agreement="confirmed",
            ),
            WorkRetraction(
                doi="10.1234/correction",
                openalex_is_retracted=True,
                crossref_is_retracted=False,
                agreement="openalex_only",
            ),
        ]
    )
    # The hyperprolific author (26 works in 2024) and a normal one.
    db.add_all(
        [
            OpenalexWorkAuthor(institution_id=inst.id, author_id="a9999999999", w_id="W1"),
            OpenalexWorkAuthor(institution_id=inst.id, author_id="a8888888888", w_id="W2"),
            OpenalexWorkAuthor(institution_id=inst.id, author_id="a8888888888", w_id="W3"),
        ]
    )
    for aid, counts in (
        ("A9999999999", [{"year": 2024, "works_count": 26}]),
        ("A8888888888", [{"year": 2024, "works_count": 5}]),
    ):
        db.add(
            SourceRecord(
                source="openalex",
                entity_type="authors",
                source_pk=aid,
                payload={"counts_by_year": counts},
                content_hash=f"hash-{aid}",
                harvested_at=datetime.now(UTC),
                harvest_run_id=run.id,
            )
        )
    db.add(
        HijackedJournalEntry(
            load_seq=0,
            title="Target  Journal of Signals!",  # title match: punctuation differs
            url="https://clone.example.com",
            issn=None,
            original_title="Target Journal of Signals",
        )
    )
    db.add(
        DoajWithdrawal(
            issn="1111-1112",
            title="Target Journal of Signals",
            withdrawn_on=date(2025, 6, 1),
            reason="Website URL no longer works",
        )
    )
    db.add(
        DoajWithdrawal(
            issn="1111-1112",
            title="Target Journal of Signals",
            withdrawn_on=date(2019, 3, 1),
            reason="Older withdrawal",
        )
    )
    # A row left from an earlier build: the full rebuild deletes it.
    db.add(JournalIntegrity(issn_l="9999-9999", hijacked={"url": "https://old.example.com"}))
    await db.flush()

    stats = await build_integrity(db)
    await db.commit()

    assert stats["with_retractions"] == 1
    assert stats["with_hijacked"] == 1
    assert stats["with_doaj_withdrawal"] == 1

    row = (
        await db.execute(select(JournalIntegrity).where(JournalIntegrity.issn_l == "1111-1111"))
    ).scalar_one()
    retr = row.retractions
    assert retr["works_total"] == 3  # W1, W2, W3
    assert retr["flagged_total"] == 2
    assert retr["confirmed_total"] == 1
    assert retr["openalex_only_total"] == 1
    assert retr["rate_per_10k"] == round(2 / 3 * 10_000, 2)
    assert {y["year"]: y["works"] for y in retr["by_year"]} == {2024: 2, 2025: 1}
    assert {y["year"]: y["flagged"] for y in retr["by_year"]} == {2024: 2, 2025: 0}

    prol = row.hyperprolific
    assert prol["authors"] == 2
    assert prol["hyperprolific"] == 1
    assert prol["share"] == 0.5

    # The hijacked entry has no ISSN; the normalized-title match applies.
    assert row.hijacked["url"] == "https://clone.example.com"
    assert row.doaj_withdrawal == {
        "withdrawn_on": "2025-06-01",
        "reason": "Website URL no longer works",
    }

    assert (
        await db.execute(select(JournalIntegrity).where(JournalIntegrity.issn_l == "9999-9999"))
    ).first() is None
