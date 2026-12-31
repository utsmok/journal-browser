"""JCT agreement-sheet header parsing, including pandas-suffixed headers,
and the index rule that keeps one agreement row per ESAC ID."""

from datetime import date
from pathlib import Path

import httpx
import pytest
from bibliofabric.jct import AgreementIndexEntry
from sqlalchemy import event, func, select

from conftest import requires_db
from journal_browser.harvest import jct
from journal_browser.harvest.jct import (
    INDEX_URL,
    JctClient,
    JctSettings,
    _store_agreement,
    _upsert_institutions,
    parse_agreement,
    parse_index,
)
from journal_browser.ingest import SourceRecord
from journal_browser.models import (
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    ManualOverride,
    RawFile,
)

SUFFIXED_ROW = {
    "Journal Name.0": "Applied Mechanics Reviews",
    "ISSN (Print)": "0003-6900",
    "ISSN (Online)": "2379-0407",
    "Journal First Seen": "2025-01-01",
    "Journal Last Seen": "2026-01-01",
    "Institution Name": "TU Delft",
    "ROR ID": "https://ror.org/02e2c7k09",
    "Institution First Seen": "2025-01-01",
    "Institution Last Seen": "2026-01-01",
}


def test_suffixed_journal_name_header_parses():
    """asme2025delft ships 'Journal Name.0' instead of 'Journal Name'."""
    journals, institutions, skipped = parse_agreement([SUFFIXED_ROW])
    assert len(journals) == 1
    assert journals[0]["Journal Name"] == "Applied Mechanics Reviews"
    assert journals[0]["ISSN (Print)"] == "0003-6900"
    assert journals[0]["ISSN (Online)"] == "2379-0407"
    assert len(institutions) == 1
    assert institutions[0]["ROR ID"] == "https://ror.org/02e2c7k09"
    assert institutions[0]["Institution Name"] == "TU Delft"
    assert skipped == 0


def test_exact_header_wins_over_suffix():
    row = dict(SUFFIXED_ROW)
    row["Journal Name"] = "Applied Mechanics Reviews: Sections"
    row["Journal Name.0"] = "Applied Mechanics Reviews"
    journals, _, skipped = parse_agreement([row])
    assert len(journals) == 1
    assert journals[0]["Journal Name"] == "Applied Mechanics Reviews: Sections"
    assert skipped == 0


def test_unrelated_suffix_is_left_alone():
    row = dict(SUFFIXED_ROW)
    row["Extra Column.2"] = "keep me"
    journals, institutions, _ = parse_agreement([row])
    assert len(institutions) == 1
    assert len(journals) == 1
    assert journals[0]["Extra Column.2"] == "keep me"


def _entry(
    esac_id: str,
    *,
    relationship: str = "",
    end_date: str = "",
    ca_only: str = "",
    data_url: str = "",
    last_reviewed: str = "",
) -> AgreementIndexEntry:
    return AgreementIndexEntry(
        **{
            "ESAC ID": esac_id,
            "Relationship": relationship,
            "End Date": end_date,
            "C/A Only": ca_only,
            "Data URL": data_url,
            "Last Reviewed": last_reviewed,
        }
    )


def test_index_keeps_first_row_with_data_url_per_esac_id():
    """38 live agreements list several relationship rows with a Data URL
    per row; the stored agreement is the first row in index order."""
    agreements = parse_index(
        [
            _entry(
                "sn2026caul",
                relationship="Hybrid & OA",
                end_date="2027-12-31",
                ca_only="Yes",
                data_url="https://sheets.test/sn-hybrid.csv",
                last_reviewed="2026-06-01",
            ),
            _entry(
                "sn2026caul",
                relationship="Nature",
                end_date="2028-12-31",
                ca_only="no",
                data_url="https://sheets.test/sn-nature.csv",
                last_reviewed="2026-07-01",
            ),
        ]
    )
    assert len(agreements) == 1
    assert agreements[0]["esac_id"] == "sn2026caul"
    assert agreements[0]["data_url"] == "https://sheets.test/sn-hybrid.csv"
    assert agreements[0]["end_date"] == "2027-12-31"
    assert agreements[0]["ca_only"] == "yes"
    assert agreements[0]["last_reviewed"] == "2026-06-01"


def test_index_row_without_data_url_does_not_claim_its_esac_id():
    """A sheet-less row is dropped first, so a later row of the same
    agreement that does carry a Data URL is still stored."""
    agreements = parse_index(
        [
            _entry("iop2026tubitak", end_date="2028-12-31"),
            _entry("iop2026tubitak", data_url="https://sheets.test/iop.csv"),
        ]
    )
    assert len(agreements) == 1
    assert agreements[0]["data_url"] == "https://sheets.test/iop.csv"


def test_index_agreement_without_any_data_url_is_not_stored():
    """The live iop2026tubitak row is the agreement's only row and has no
    Data URL: no sheet can be fetched, no Deal row is built."""
    assert parse_index([_entry("iop2026tubitak", end_date="2028-12-31")]) == []


def test_index_rows_without_esac_id_are_dropped():
    assert parse_index(
        [
            _entry("", data_url="https://sheets.test/x.csv"),
            _entry("aaa2026test", data_url="https://sheets.test/a.csv"),
        ]
    ) == [
        {
            "esac_id": "aaa2026test",
            "end_date": "",
            "ca_only": "",
            "data_url": "https://sheets.test/a.csv",
            "last_reviewed": "",
            "raw": {
                "ESAC ID": "aaa2026test",
                "Relationship": "",
                "End Date": "",
                "C/A Only": "",
                "Data URL": "https://sheets.test/a.csv",
                "Last Reviewed": "",
            },
        }
    ]


_SHEET_HEADER = (
    "Journal Name,ISSN (Print),ISSN (Online),Journal First Seen,Journal Last Seen,"
    "Institution Name,ROR ID,Institution First Seen,Institution Last Seen"
)


def _sheet_row(journal: str, issn_p: str, issn_o: str, institution: str, ror: str) -> str:
    seen = "2025-01-01"
    return f"{journal},{issn_p},{issn_o},{seen},2026-01-01,{institution},{ror},{seen},2026-01-01"


@requires_db
async def test_main_stores_one_deal_per_agreement_and_lands_sheets(db, tmp_path, monkeypatch):
    """The full main() path over a mocked JctClient: the index's first row
    with a Data URL wins per ESAC ID, a row without a Data URL stores no
    deal, a failed sheet download isolates to one agreement, and landing +
    source_records carry the sheet bytes and the verbatim row dicts."""
    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    from journal_browser.config import reset_settings_cache

    reset_settings_cache()

    hybrid_url = "https://sheets.test/aaa-hybrid.csv"
    nature_url = "https://sheets.test/aaa-nature.csv"
    bbb_url = "https://sheets.test/bbb.csv"
    dead_url = "https://sheets.test/zzz.csv"
    index_csv = "\n".join(
        [
            "ESAC ID,Relationship,End Date,C/A Only,Data URL,Last Reviewed",
            f"aaa2026test,Hybrid & OA,2027-12-31,yes,{hybrid_url},2026-06-01",
            f"aaa2026test,Nature,2028-12-31,no,{nature_url},2026-07-01",
            "tub2026test,No sheet,2028-12-31,yes,,2026-06-08",
            f"bbb2025test,,2026-12-31,no,{bbb_url},2026-05-01",
            f"zzz404test,,2026-12-31,no,{dead_url},2026-05-01",
            "",
        ]
    )
    sheets = {
        hybrid_url: "\n".join(
            [
                _SHEET_HEADER,
                _sheet_row(
                    "Journal A", "0001-0001", "1001-100X", "TU Delft", "https://ror.org/02e2c7k09"
                ),
                _sheet_row(
                    "Journal B", "0002-0002", "1002-1009", "TU Delft", "https://ror.org/02e2c7k09"
                ),
                "",
            ]
        ),
        nature_url: "unused: the first index row wins",
        bbb_url: "\n".join(
            [
                _SHEET_HEADER,
                _sheet_row(
                    "Journal C", "0003-0003", "1003-1008", "Uni Basel", "https://ror.org/02s376c52"
                ),
                "",
            ]
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == INDEX_URL:
            return httpx.Response(200, text=index_csv)
        if url == dead_url:
            return httpx.Response(404)
        return httpx.Response(200, text=sheets[url])

    def factory() -> JctClient:
        return JctClient(
            settings=JctSettings(max_requests_per_second=10_000, max_retries=0),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr(jct, "_build_client", factory)

    stats = await jct.main(db)

    assert stats["agreements"] == 2
    assert stats["agreements_failed"] == 1
    assert stats["failed_downloads"][0]["esac_id"] == "zzz404test"
    assert stats["journals"] == 3
    assert stats["institutions"] == 2
    assert stats["skipped_no_issn"] == 0
    assert stats["sheets_withheld"] == []

    deals = {d.esac_id: d for d in (await db.scalars(select(Deal))).all()}
    assert set(deals) == {"aaa2026test", "bbb2025test"}
    aaa = deals["aaa2026test"]
    assert aaa.jct_data_url == hybrid_url  # the first index row won, not Nature's
    assert aaa.last_reviewed == date(2026, 6, 1)
    assert aaa.corresponding_authors_only is True
    assert aaa.status == "current"
    assert aaa.start_year == 2026 and aaa.consortium == "test"
    assert deals["bbb2025test"].jct_data_url == bbb_url

    assert (await db.scalar(select(func.count()).select_from(DealJournal))) == 3
    assert (await db.scalar(select(func.count()).select_from(DealInstitution))) == 2
    assert (await db.scalars(select(Institution.ror))).all() == [
        "https://ror.org/02e2c7k09",
        "https://ror.org/02s376c52",
    ]

    raw = (await db.scalars(select(RawFile).order_by(RawFile.entity_type))).all()
    assert [(r.entity_type, r.source_pk) for r in raw] == [
        ("agreement", "aaa2026test"),
        ("agreement", "bbb2025test"),
        ("index", ""),
    ]
    landed = {p.name for p in Path(tmp_path).rglob("*.csv")}
    assert all(Path(r.path).name in landed for r in raw)

    records = {
        r.source_pk: r.payload
        for r in (await db.scalars(select(SourceRecord).where(SourceRecord.source == "jct"))).all()
    }
    assert set(records) == {"aaa2026test", "bbb2025test"}
    assert records["aaa2026test"]["index_row"] == {
        "ESAC ID": "aaa2026test",
        "Relationship": "Hybrid & OA",
        "End Date": "2027-12-31",
        "C/A Only": "yes",
        "Data URL": hybrid_url,
        "Last Reviewed": "2026-06-01",
    }
    assert records["aaa2026test"]["journals"][0] == {
        "Journal Name": "Journal A",
        "ISSN (Print)": "0001-0001",
        "ISSN (Online)": "1001-100X",
        "Journal First Seen": "2025-01-01",
        "Journal Last Seen": "2026-01-01",
        "Institution Name": "TU Delft",
        "ROR ID": "https://ror.org/02e2c7k09",
        "Institution First Seen": "2025-01-01",
        "Institution Last Seen": "2026-01-01",
    }
    assert records["aaa2026test"]["institutions"][0]["ROR ID"] == "https://ror.org/02e2c7k09"


@requires_db
async def test_first_row_download_failure_and_bad_sheet_isolate_and_land_raw(
    db, tmp_path, monkeypatch
):
    """If the first agreement returns 404 and the second has malformed sheet
    headers, run_harvest keeps going (start_run committed before body +
    begin_nested savepoints), the malformed sheet's raw CSV is still landed,
    and agreement #3 stores cleanly."""
    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    from journal_browser.config import reset_settings_cache

    reset_settings_cache()

    dead_url = "https://sheets.test/first404.csv"
    bad_url = "https://sheets.test/bad-sheet.csv"
    good_url = "https://sheets.test/good-sheet.csv"
    index_csv = "\n".join(
        [
            "ESAC ID,Relationship,End Date,C/A Only,Data URL,Last Reviewed",
            f"aaa404first,,2027-12-31,no,{dead_url},2026-05-01",
            f"bbb2026bad,,2027-12-31,no,{bad_url},2026-05-01",
            f"ccc2026good,,2027-12-31,no,{good_url},2026-05-01",
            "",
        ]
    )
    good_sheet = "\n".join(
        [
            _SHEET_HEADER,
            _sheet_row("Good Journal", "0003-0003", "", "TU Delft", "https://ror.org/02e2c7k09"),
            "",
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == INDEX_URL:
            return httpx.Response(200, text=index_csv)
        if url == dead_url:
            return httpx.Response(404)
        if url == bad_url:
            return httpx.Response(200, text="Not,A,Valid,JCT,Header\n1,2,3,4,5\n")
        return httpx.Response(200, text=good_sheet)

    def factory() -> JctClient:
        return JctClient(
            settings=JctSettings(max_requests_per_second=10_000, max_retries=0),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr(jct, "_build_client", factory)
    stats = await jct.main(db)

    assert stats["agreements"] == 1
    assert stats["agreements_failed"] == 2
    assert [d.esac_id for d in (await db.scalars(select(Deal))).all()] == ["ccc2026good"]
    raw_pks = {
        r.source_pk
        for r in (await db.scalars(select(RawFile).where(RawFile.entity_type == "agreement"))).all()
    }
    assert {"bbb2026bad", "ccc2026good"} <= raw_pks


async def test_download_with_retry_retries_503_and_cleans_partial(tmp_path):
    from bibliofabric.exceptions import APIError

    from journal_browser.harvest.common import download_with_retry

    dest = tmp_path / "sheet.csv"
    attempts = {"n": 0}

    async def attempt():
        attempts["n"] += 1
        dest.write_bytes(b"partial")
        if attempts["n"] == 1:
            raise APIError(
                "503",
                response=httpx.Response(
                    503, request=httpx.Request("GET", "https://sheets.test/a.csv")
                ),
            )
        dest.write_bytes(b"complete")

    await download_with_retry(attempt, dest, retries=2, backoff_s=0.0, label="test")
    assert attempts["n"] == 2
    assert dest.read_bytes() == b"complete"


def _agreement(esac_id: str, url: str = "https://sheets.test/a.csv") -> dict[str, str]:
    return {
        "esac_id": esac_id,
        "end_date": "2027-12-31",
        "ca_only": "yes",
        "data_url": url,
        "last_reviewed": "2026-06-01",
    }


@requires_db
async def test_store_agreement_bounded_query_count(db):
    """Storing 5,000 journals and 500 institutions executes fewer than 20 SQL
    statements (instead of > 6,000) on both initial insert and re-ingestion."""
    agreement = _agreement("big2026test", "https://sheets.test/big.csv")
    journals = [
        {
            "Journal Name": f"Journal {i}",
            "ISSN (Print)": "",
            "ISSN (Online)": f"{1000 + i // 1000:04d}-{i % 1000:04d}",
            "Journal First Seen": "2025-01-01",
            "Journal Last Seen": "2026-01-01",
        }
        for i in range(5_000)
    ]
    institutions = [
        {
            "Institution Name": f"Institution {i}",
            "ROR ID": f"https://ror.org/0{i:08x}",
            "Institution First Seen": "2025-01-01",
            "Institution Last Seen": "2026-01-01",
        }
        for i in range(500)
    ]

    statements: list[str] = []

    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    sync_engine = db.bind.sync_engine
    event.listen(sync_engine, "before_cursor_execute", _count_sql)
    try:
        await _store_agreement(
            db, agreement, journals, institutions, fetched_at="2026-06-01T00:00:00+00:00"
        )
        first_run_queries = len(statements)

        statements.clear()
        await _store_agreement(
            db, agreement, journals, institutions, fetched_at="2026-06-02T00:00:00+00:00"
        )
        second_run_queries = len(statements)
    finally:
        event.remove(sync_engine, "before_cursor_execute", _count_sql)

    await db.commit()

    assert first_run_queries < 20, f"expected < 20 queries on first run, got {first_run_queries}"
    assert second_run_queries < 20, f"expected < 20 queries on second run, got {second_run_queries}"
    assert (await db.scalar(select(func.count()).select_from(DealJournal))) == 5_000
    assert (await db.scalar(select(func.count()).select_from(Institution))) == 500
    assert (await db.scalar(select(func.count()).select_from(DealInstitution))) == 500


@requires_db
async def test_store_agreement_deduplicates_normalized_issn_keeping_last(db):
    """Duplicate normalized ISSNs under different titles upsert cleanly without
    a PostgreSQL cardinality violation and retain the last row's metadata."""
    agreement = _agreement("dup2026test", "https://sheets.test/dup.csv")
    journals = [
        {
            "Journal Name": "First Title",
            "ISSN (Print)": "1234-567x",
            "ISSN (Online)": "",
            "Journal First Seen": "2024-01-01",
            "Journal Last Seen": "2025-01-01",
        },
        {
            "Journal Name": "Updated Title",
            "ISSN (Print)": "",
            "ISSN (Online)": "1234567X",
            "Journal First Seen": "2025-02-01",
            "Journal Last Seen": "2026-03-01",
        },
    ]

    await _store_agreement(db, agreement, journals, [], fetched_at="2026-06-01T00:00:00+00:00")
    await db.commit()

    rows = (await db.scalars(select(DealJournal))).all()
    assert len(rows) == 1
    assert rows[0].issn == "1234-567X"
    assert rows[0].journal_name == "Updated Title"
    assert rows[0].first_seen == "2025-02-01"
    assert rows[0].last_seen == "2026-03-01"


@requires_db
async def test_store_agreement_handles_institution_name_collisions_and_preserves_existing(db):
    """Two new institutions sharing a name in one sheet both insert cleanly
    (second gets the ROR suffix); collisions with existing DB rows also get
    suffixed, and existing rows matched by ROR keep their reconciled names."""
    existing = Institution(
        name="Reconciled Name",
        ror="https://ror.org/000000001",
        code="rec",
        active=True,
    )
    db.add(existing)
    await db.commit()

    agreement = _agreement("col2026test", "https://sheets.test/col.csv")
    institutions = [
        {
            "Institution Name": "Open University",
            "ROR ID": "https://ror.org/0000000a1",
            "Institution First Seen": "2025-01-01",
            "Institution Last Seen": "2026-01-01",
        },
        {
            "Institution Name": "Open University",
            "ROR ID": "https://ror.org/0000000a2",
            "Institution First Seen": "2025-01-01",
            "Institution Last Seen": "2026-01-01",
        },
        {
            "Institution Name": "Overwritten Attempt",
            "ROR ID": "https://ror.org/000000001",
            "Institution First Seen": "2025-01-01",
            "Institution Last Seen": "2026-01-01",
        },
    ]

    cache: dict[str, int] = {}
    await _store_agreement(
        db,
        agreement,
        [],
        institutions,
        fetched_at="2026-06-01T00:00:00+00:00",
        institution_cache=cache,
    )
    await db.commit()

    # Second agreement introduces a third "Open University" colliding with DB.
    agreement2 = _agreement("col2026test2", "https://sheets.test/col2.csv")
    await _store_agreement(
        db,
        agreement2,
        [],
        [
            {
                "Institution Name": "Open University",
                "ROR ID": "https://ror.org/0000000a3",
                "Institution First Seen": "2025-01-01",
                "Institution Last Seen": "2026-01-01",
            },
            {
                "Institution Name": "Open University",
                "ROR ID": "https://ror.org/0000000a1",
                "Institution First Seen": "2025-01-01",
                "Institution Last Seen": "2026-06-01",
            },
        ],
        fetched_at="2026-06-02T00:00:00+00:00",
        institution_cache=cache,
    )
    await db.commit()

    by_ror = {inst.ror: inst for inst in (await db.scalars(select(Institution))).all()}
    assert by_ror["https://ror.org/0000000a1"].name == "Open University"
    assert by_ror["https://ror.org/0000000a2"].name == "Open University [0000000a2]"
    assert by_ror["https://ror.org/0000000a3"].name == "Open University [0000000a3]"
    assert by_ror["https://ror.org/000000001"].name == "Reconciled Name"
    assert set(cache) == {
        "https://ror.org/000000001",
        "https://ror.org/0000000a1",
        "https://ror.org/0000000a2",
        "https://ror.org/0000000a3",
    }


@requires_db
async def test_store_agreement_preserves_excluded_journals_and_removed_institutions(db):
    """Batched upserts keep deal_journals.excluded=true intact and do not
    resurrect deal_institutions rows tombstoned in manual_overrides."""
    agreement = _agreement("cur2026test", "https://sheets.test/cur.csv")
    journals = [
        {
            "Journal Name": "Kept Journal",
            "ISSN (Print)": "",
            "ISSN (Online)": "1111-1111",
            "Journal First Seen": "2025-01-01",
            "Journal Last Seen": "2026-01-01",
        },
        {
            "Journal Name": "Excluded Journal",
            "ISSN (Print)": "",
            "ISSN (Online)": "2222-2222",
            "Journal First Seen": "2025-01-01",
            "Journal Last Seen": "2026-01-01",
        },
    ]
    institutions = [
        {
            "Institution Name": "Kept Inst",
            "ROR ID": "https://ror.org/0000000b1",
            "Institution First Seen": "2025-01-01",
            "Institution Last Seen": "2026-01-01",
        },
        {
            "Institution Name": "Removed Inst",
            "ROR ID": "https://ror.org/0000000b2",
            "Institution First Seen": "2025-01-01",
            "Institution Last Seen": "2026-01-01",
        },
    ]

    await _store_agreement(
        db, agreement, journals, institutions, fetched_at="2026-06-01T00:00:00+00:00"
    )
    await db.commit()

    deal = await db.scalar(select(Deal).where(Deal.esac_id == "cur2026test"))
    assert deal is not None
    excluded_row = await db.scalar(
        select(DealJournal).where(DealJournal.deal_id == deal.id, DealJournal.issn == "2222-2222")
    )
    assert excluded_row is not None
    excluded_row.excluded = True

    removed_inst = await db.scalar(
        select(Institution).where(Institution.ror == "https://ror.org/0000000b2")
    )
    assert removed_inst is not None
    removed_link = await db.scalar(
        select(DealInstitution).where(
            DealInstitution.deal_id == deal.id,
            DealInstitution.institution_id == removed_inst.id,
        )
    )
    assert removed_link is not None
    await db.delete(removed_link)
    db.add(
        ManualOverride(
            table_name="deal_institutions",
            row_key=f"{deal.id}:{removed_inst.id}",
            field="removed",
            value=True,
        )
    )
    await db.commit()

    # Re-ingest with updated metadata; excluded flag and removal tombstone must stick.
    updated_journals = [
        {**journals[0], "Journal Last Seen": "2026-06-01"},
        {
            **journals[1],
            "Journal Name": "Excluded Journal Renamed",
            "Journal Last Seen": "2026-06-01",
        },
    ]
    updated_institutions = [
        {**institutions[0], "Institution Last Seen": "2026-06-01"},
        {**institutions[1], "Institution Last Seen": "2026-06-01"},
    ]
    await _store_agreement(
        db,
        agreement,
        updated_journals,
        updated_institutions,
        fetched_at="2026-06-02T00:00:00+00:00",
    )
    deal_id = deal.id
    await db.commit()
    db.expire_all()

    j_by_issn = {
        j.issn: j
        for j in (await db.scalars(select(DealJournal).where(DealJournal.deal_id == deal_id))).all()
    }
    assert j_by_issn["1111-1111"].excluded is False
    assert j_by_issn["1111-1111"].last_seen == "2026-06-01"
    assert j_by_issn["2222-2222"].excluded is True
    assert j_by_issn["2222-2222"].journal_name == "Excluded Journal Renamed"

    link_inst_ids = set(
        (
            await db.scalars(
                select(DealInstitution.institution_id).where(DealInstitution.deal_id == deal_id)
            )
        ).all()
    )
    kept_inst = await db.scalar(
        select(Institution).where(Institution.ror == "https://ror.org/0000000b1")
    )
    assert kept_inst is not None
    assert link_inst_ids == {kept_inst.id}


@requires_db
async def test_failing_agreement_rolls_back_without_poisoning_cache(db):
    """A failing agreement rolls back its savepoint and leaves the
    cross-agreement institution cache untouched, the way main() threads a
    per-agreement copy through _store_agreement and merges only after
    ingest.commit()."""
    ror_names = {
        "https://ror.org/0000000c1": "Rolled Back Inst",
        "https://ror.org/0000000c2": "Also Rolled Back",
    }
    institution_cache: dict[str, int] = {}
    agreement_cache = dict(institution_cache)
    with pytest.raises(RuntimeError, match="agreement failed"):
        async with db.begin_nested():
            resolved = await _upsert_institutions(db, ror_names, cache=agreement_cache)
            assert set(resolved) == set(ror_names)
            assert agreement_cache == resolved  # copy saw the savepoint's ids
            raise RuntimeError("agreement failed after institution upserts")
    # Savepoint rolled back: no institutions were kept, and the outer cache
    # the next agreement starts from never learned the rolled-back ids.
    rolled_back = (
        await db.scalars(select(Institution.ror).where(Institution.ror.in_(ror_names)))
    ).all()
    assert rolled_back == []
    assert institution_cache == {}

    # The next agreement re-resolves and inserts fresh rows.
    agreement_cache = dict(institution_cache)
    resolved_again = await _upsert_institutions(db, ror_names, cache=agreement_cache)
    await db.commit()
    assert set(resolved_again) == set(ror_names)
    assert institution_cache.update(agreement_cache) is None
    assert institution_cache == resolved_again
    stored = set(
        (await db.scalars(select(Institution.ror).where(Institution.ror.in_(ror_names)))).all()
    )
    assert stored == set(ror_names)
