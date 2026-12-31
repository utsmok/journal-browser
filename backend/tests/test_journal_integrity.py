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
from journal_browser.harvest.journal_integrity import (
    build_integrity,
    load_hijacked,
    normalize_title,
)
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
from websources.doaj_changelog.parse import (
    MAX_SKIPPED_SAMPLES,
    parse_doaj_changelog,
    parse_doaj_changelog_with_stats,
)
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
    assert entries[0].issns == ("2097-1338",)
    assert entries[0].original_issn is None
    assert entries[0].original_issns == ()
    assert entries[0].url == "https://www.ajnmu-20971338.com/"
    assert entries[1].issn == "1234-567X"  # normalized from 1234-567X
    assert entries[1].issns == ("1234-567X",)
    assert entries[1].original_issn == "1234-5678"  # checksum-valid, kept
    assert entries[1].original_issns == ("1234-5678",)
    assert entries[2].issn is None  # "abcd" is not ISSN-shaped
    assert entries[2].issns == ()
    # The title-less trailing row is dropped.
    assert all(e.title for e in entries)


def _make_hijacked_csv(data_rows: list[list[str]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Preamble note"])
    writer.writerow(
        [
            "",
            "Hijacked Journal Title",
            "URL (Hijacked)",
            "ISSN (Hijacked)",
            "Original journal",
            "ISSN (Original)",
            " URL (Original Journal)",
        ]
    )
    writer.writerows(data_rows)
    return buf.getvalue().encode("utf-8")


def test_hijacked_sheet_extracts_multiple_issns_and_handles_stray_text() -> None:
    csv_bytes = _make_hijacked_csv(
        [
            [
                "",
                "Comma Separated",
                "https://comma.example.com",
                "2097-1338, 9059-0317",
                "Original Comma",
                "1941-6520,  1941-6067",
                "",
            ],
            [
                "",
                "Semicolon And Unspaced",
                "https://semi.example.com",
                "1517-4492; 2178-7727",
                "Original Unspaced",
                "1988-2955,0211-3589",
                "",
            ],
            [
                "",
                "Stray Text And Duplicates",
                "https://stray.example.com",
                "0032-423x; 2694-4839 (its own registered ISSN), 0032-423X",
                "Original Mixed",
                "0067-270X, 19455534",
                "",
            ],
            [
                "",
                "En Dash And Truncated",
                "https://dash.example.com",
                "1960\u20131360",
                "Original Truncated",
                "2408-007; 2407-9529",
                "",
            ],
            [
                "",
                "Non ISSN Values",
                "https://none.example.com",
                "NLM ID: 9918334487706676",
                "Original Empty",
                "n/a",
                "",
            ],
        ]
    )
    entries = parse_hijacked_sheet(csv_bytes)
    assert len(entries) == 5

    assert entries[0].issn == "2097-1338"
    assert entries[0].issns == ("2097-1338", "9059-0317")
    assert entries[0].original_issn == "1941-6520"
    assert entries[0].original_issns == ("1941-6520", "1941-6067")

    assert entries[1].issn == "1517-4492"
    assert entries[1].issns == ("1517-4492", "2178-7727")
    assert entries[1].original_issn == "1988-2955"
    assert entries[1].original_issns == ("1988-2955", "0211-3589")

    # Lowercase x normalized to X and duplicates removed while preserving sheet order.
    assert entries[2].issn == "0032-423X"
    assert entries[2].issns == ("0032-423X", "2694-4839")
    assert entries[2].original_issn == "0067-270X"
    assert entries[2].original_issns == ("0067-270X", "1945-5534")

    assert entries[3].issn == "1960-1360"
    assert entries[3].issns == ("1960-1360",)
    assert entries[3].original_issn == "2407-9529"
    assert entries[3].original_issns == ("2407-9529",)

    assert entries[4].issn is None
    assert entries[4].issns == ()
    assert entries[4].original_issn is None
    assert entries[4].original_issns == ()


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


def _doaj_workbook(rows: list[list[object]]) -> bytes:
    import openpyxl

    from websources.doaj_changelog.client import WITHDRAWN_TAB

    wb = openpyxl.Workbook()
    sheet = wb.active
    assert sheet is not None
    sheet.title = WITHDRAWN_TAB
    sheet.append(["Preamble note"])
    sheet.append(["Journal Title", "ISSN", "Date Removed (dd/mm/yyyy)", "Reason"])
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def test_doaj_changelog_hardened_parsing_and_drop_telemetry() -> None:
    data = _doaj_workbook(
        [
            # Completely empty separator row must be ignored, not counted as skipped.
            [None, None, None, None],
            # Multi-ISSN comma-separated cell fans out in sheet order.
            [
                "Accounting and Finance Research",
                "1927-5986, 1927-5994",
                date(2015, 9, 11),
                "Journal not adhering to Best practice",
            ],
            # Duplicate ISSN within one cell is deduplicated.
            [
                "Duplicate Cell Journal",
                "1927-5986, 1927-5986",
                date(2015, 9, 12),
                "Ceased publishing",
            ],
            # Annotated old-ISSN cell extracts both tokens.
            [
                "Integrative Journal of Medical Sciences",
                "2658-8218 (old ISSN: 2336-0313)",
                date(2020, 12, 23),
                "Journal not adhering to Best practice",
            ],
            # Trailing UTF-8 BOM and leading NBSP stripped.
            [
                "\xa0e-International Journal of Educational Research\ufeff",
                "1309-6265\ufeff",
                date(2017, 4, 25),
                "Journal not adhering to Best practice",
            ],
            # Float and int numeric Excel ISSNs zero-padded to 8 digits.
            [
                "Annals of Innovation and Entrepreneurship",
                16544951.0,
                date(2014, 5, 11),
                "Ceased publishing",
            ],
            [
                "Leading Zero Numeric Journal",
                1234567,
                date(2014, 6, 1),
                "Ceased publishing",
            ],
            # 7-digit hyphenated ISSNs missing a leading zero.
            ["Journal of Psychiatry and Brain Science", "398-385X", date(2019, 11, 26), "Reason A"],
            ["Eurasian Journal of Social Sciences", "148-0214", date(2019, 7, 9), "Reason B"],
            ["Music Performance Research", "755-9219", date(2017, 5, 16), "Inactive"],
            # Quarter date strings resolve to first day of quarter.
            ["Quarter One Journal", "1111-2222", "Q1, 2014", "Ceased publishing"],
            ["Quarter Two Journal", "1111-2223", "Q2 2014", "Ceased publishing"],
            ["Quarter Three Journal", "1111-2224", "Q3,2014", "Ceased publishing"],
            ["Quarter Four Journal", "1111-2225", "Q4 2015", "Ceased publishing"],
            # Unrecoverable rows: blank ISSNs, malformed ISSNs, unparsed date.
            ["Blank ISSN Journal", None, date(2021, 8, 16), "Reason"],
            ["BOM Only ISSN Journal", "\ufeff \xa0", date(2021, 8, 16), "Reason"],
            [
                "\xa0Advances in Petroleum Exploration and Development",
                "1925-542",
                date(2015, 10, 23),
                "Journal not adhering to Best practice",
            ],
            ["Fractional Float ISSN", 12.34, date(2015, 10, 23), "Reason"],
            # Small numerics (years, date serials) must not zero-pad into fake ISSNs.
            ["Year-like Int ISSN", 2014, date(2015, 10, 23), "Reason"],
            ["Year-like Float ISSN", 2014.0, date(2015, 10, 23), "Reason"],
            ["Bad Date Journal", "4444-5555", "not-a-date", "Reason"],
        ]
    )

    result = parse_doaj_changelog_with_stats(data)
    assert [(e.issn, e.title, e.withdrawn_on) for e in result.entries] == [
        ("1927-5986", "Accounting and Finance Research", date(2015, 9, 11)),
        ("1927-5994", "Accounting and Finance Research", date(2015, 9, 11)),
        ("1927-5986", "Duplicate Cell Journal", date(2015, 9, 12)),
        ("2658-8218", "Integrative Journal of Medical Sciences", date(2020, 12, 23)),
        ("2336-0313", "Integrative Journal of Medical Sciences", date(2020, 12, 23)),
        ("1309-6265", "e-International Journal of Educational Research", date(2017, 4, 25)),
        ("1654-4951", "Annals of Innovation and Entrepreneurship", date(2014, 5, 11)),
        ("0123-4567", "Leading Zero Numeric Journal", date(2014, 6, 1)),
        ("0398-385X", "Journal of Psychiatry and Brain Science", date(2019, 11, 26)),
        ("0148-0214", "Eurasian Journal of Social Sciences", date(2019, 7, 9)),
        ("0755-9219", "Music Performance Research", date(2017, 5, 16)),
        ("1111-2222", "Quarter One Journal", date(2014, 1, 1)),
        ("1111-2223", "Quarter Two Journal", date(2014, 4, 1)),
        ("1111-2224", "Quarter Three Journal", date(2014, 7, 1)),
        ("1111-2225", "Quarter Four Journal", date(2015, 10, 1)),
    ]
    assert result.skipped_count == 7
    assert result.skipped_by_reason == {
        "blank_issn": 2,
        "malformed_issn": 4,
        "unparsed_date": 1,
    }
    assert len(result.sample_skipped) == 7
    assert result.sample_skipped[2].reason == "malformed_issn"
    assert result.sample_skipped[2].raw_issn == "1925-542"
    assert result.sample_skipped[2].title == "Advances in Petroleum Exploration and Development"
    # Backward-compatible wrapper returns the exact same entry list.
    assert parse_doaj_changelog(data) == result.entries


def test_doaj_changelog_bounds_skipped_samples() -> None:
    rows: list[list[object]] = [
        [f"Blank {idx}", None, date(2020, 1, 1), "Reason"] for idx in range(MAX_SKIPPED_SAMPLES + 5)
    ]
    result = parse_doaj_changelog_with_stats(_doaj_workbook(rows))
    assert result.entries == []
    assert result.skipped_count == MAX_SKIPPED_SAMPLES + 5
    assert result.skipped_by_reason == {"blank_issn": MAX_SKIPPED_SAMPLES + 5}
    assert len(result.sample_skipped) == MAX_SKIPPED_SAMPLES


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


@requires_db
async def test_load_hijacked_and_build_integrity_match_secondary_issn(db, monkeypatch):
    """load_hijacked persists all extracted ISSNs per cell, and build_integrity
    matches a journal against any listed print or electronic ISSN even when
    its title differs from the sheet."""
    csv_bytes = _make_hijacked_csv(
        [
            [
                "",
                "Sheet Clone Name",
                "https://multi-issn-clone.example.com",
                "2097-1338, 9059-0317",
                "Real Multi Journal",
                "1517-4492; 2178-7727",
                "",
            ],
            [
                "",
                "Title Only Clone",
                "https://title-only.example.com",
                "n/a",
                "Title Only Original",
                "",
                "",
            ],
        ]
    )

    async def _fake_landing_fetch(_session, _ingest, _file) -> bytes:
        return csv_bytes

    monkeypatch.setattr(
        "journal_browser.harvest.journal_integrity._landing_fetch", _fake_landing_fetch
    )

    load_stats = await load_hijacked(db)
    assert load_stats["entries"] == 2

    stored = (
        (await db.execute(select(HijackedJournalEntry).order_by(HijackedJournalEntry.load_seq)))
        .scalars()
        .all()
    )
    assert len(stored) == 2
    assert stored[0].issn == "2097-1338"
    assert stored[0].issns == ["2097-1338", "9059-0317"]
    assert stored[0].original_issn == "1517-4492"
    assert stored[0].original_issns == ["1517-4492", "2178-7727"]
    assert stored[1].issn is None
    assert stored[1].issns == []
    assert stored[1].original_issn is None
    assert stored[1].original_issns == []

    # Journal matched via the SECOND ISSN in the hijacked cell, with a different title.
    second_issn_journal = journal_factory(
        "9059-0317", title="Completely Different Catalog Title", issns=["9059-0317"]
    )
    # Journal matched via normalized title fallback when hijacked row has no ISSN.
    title_fallback_journal = journal_factory("3333-4444", title="Title Only Clone!")
    db.add_all([second_issn_journal, title_fallback_journal])
    await db.flush()

    build_stats = await build_integrity(db)
    await db.commit()

    assert build_stats["with_hijacked"] == 2
    matched_by_second = (
        await db.execute(select(JournalIntegrity).where(JournalIntegrity.issn_l == "9059-0317"))
    ).scalar_one()
    assert matched_by_second.hijacked == {
        "title": "Sheet Clone Name",
        "url": "https://multi-issn-clone.example.com",
        "original_title": "Real Multi Journal",
    }

    matched_by_title = (
        await db.execute(select(JournalIntegrity).where(JournalIntegrity.issn_l == "3333-4444"))
    ).scalar_one()
    assert matched_by_title.hijacked == {
        "title": "Title Only Clone",
        "url": "https://title-only.example.com",
        "original_title": "Title Only Original",
    }
