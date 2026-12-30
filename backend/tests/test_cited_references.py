"""References-export tests: the Marco xlsx/csv endpoints, per-DOI
statuses, the coverage table and the citing journals — every number
asserted on the scenario seeded by test_cited_api's cited_api fixture
(ut 2020+, citing years 2021/2022, 6 facts)."""

import asyncio
import csv
import io
import tempfile
import time
import zipfile
from types import SimpleNamespace
from typing import Any

import openpyxl
import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.models import (
    CitedReferenceFact,
    CitingWorkRef,
    HarvestRun,
    OpenalexWork,
    ReadDeal,
    Work,
)
from test_cited_api import C2, ISSN_A, ISSN_B, S2, cited_api  # noqa: F401


async def _give_citing_journals(db, ut):
    """w1 appeared in Journal A and w2 in Journal B. w3 carries no journal
    ISSN-L; only its OpenAlex source names the venue. The Journal B
    references (C2) fall under a read agreement."""
    (await db.get(Work, (ut.id, "w1"))).journal_issn_l = ISSN_A
    (await db.get(Work, (ut.id, "w2"))).journal_issn_l = ISSN_B
    db.add(journal_factory(ISSN_B, openalex_id=S2, title="Journal B"))
    db.add(OpenalexWork(institution_id=ut.id, w_id="W3", venue_name="NeurIPS Proceedings"))
    rd = ReadDeal(
        institution_id=ut.id,
        key="citing-deal",
        name="Citing Deal",
        kind="read_only",
        evidence="budget_list",
    )
    db.add(rd)
    await db.flush()
    facts = await db.scalars(select(CitedReferenceFact).where(CitedReferenceFact.cited_w_id == C2))
    for fact in facts:
        fact.read_deal_id = rd.id
    await db.commit()


@requires_db
async def test_references_xlsx(cited_api, client, db):  # noqa: F811
    run_id = (await db.execute(select(HarvestRun.id).limit(1))).scalar()
    assert run_id
    resp = await client.get("/api/v1/ut/cited/references.xlsx?cy=2021-2022")
    assert resp.status_code == 200
    assert "spreadsheetml" in resp.headers["content-type"]
    assert resp.headers["content-disposition"].endswith('ut-references.xlsx"')

    book = openpyxl.load_workbook(io.BytesIO(resp.content))
    assert book.sheetnames == ["references", "per_doi", "citing_journals", "coverage", "about"]

    refs = list(book["references"].iter_rows(values_only=True))
    assert refs[0] == (
        "citing_doi",
        "citing_pure_uuid",
        "citing_title",
        "citing_year",
        "citing_type",
        "citing_journal_title",
        "citing_issn_l",
        "citing_faculties",
        "citing_groups",
        "cited_w_id",
        "cited_doi",
        "cited_title",
        "cited_year",
        "journal_title",
        "issn_l",
        "source_type",
        "publisher",
        "oa_status",
        "publishing_deal",
        "read_access",
    )
    assert len(refs) - 1 == 6  # one row per fact
    by_work = {}
    for row in refs[1:]:
        by_work.setdefault(row[1], []).append(row)
    w1_rows = by_work["w1"]
    assert {r[9] for r in w1_rows} == {"W1000000000", "W2000000000"}
    deal_row = next(r for r in w1_rows if r[9] == "W1000000000")
    assert deal_row[13] == "Journal A"  # journal_title
    assert deal_row[14] == ISSN_A
    assert deal_row[18] == "Deal Publisher A"  # publishing_deal
    assert deal_row[19] is None  # read_access, no read deals seeded: a blank cell
    own_row = next(r for r in by_work["w3"] if r[9] == "W4000000000")
    assert own_row[13] is None  # no journal
    assert own_row[16] in (None, "")  # publisher
    # No citing work in the scenario has a journal.
    assert all(r[5] is None and r[6] is None for r in refs[1:])

    per_doi = list(book["per_doi"].iter_rows(values_only=True))
    assert per_doi[0] == (
        "citing_doi",
        "pure_uuid",
        "title",
        "year",
        "type",
        "journal_title",
        "issn_l",
        "faculties",
        "groups",
        "n_references",
        "n_with_journal",
        "journals",
        "truncated",
    )
    rows = {r[1]: r for r in per_doi[1:]}
    assert rows["w1"][9] == 2
    assert rows["w1"][10] == 2
    assert rows["w1"][11] == "Journal A [1111-1111] ¦ Journal B [2222-2222]"
    assert rows["w1"][12] is False
    assert rows["w3"][10] == 1  # C4 has no journal
    assert rows["w3"][11].count("[no source]") == 1

    # No citing work in the scenario has a journal: one row for all three.
    citing = list(book["citing_journals"].iter_rows(values_only=True))
    assert citing[0] == (
        "journal_title",
        "issn_l",
        "citing_works",
        "references",
        "references_per_work",
        "cited_journals",
        "read_covered_share",
    )
    assert citing[1:] == [("[no journal]", None, 3, 6, 2.0, 2, 0.0)]  # blank ISSN-L cell

    coverage = list(book["coverage"].iter_rows(values_only=True))
    assert coverage[0] == (
        "year",
        "faculty",
        "pure_works",
        "with_doi",
        "openalex_matched",
        "with_references",
        "references",
    )
    per_year = {r[0]: r for r in coverage[1:]}
    assert per_year[2021][2] == 2  # w1, w3
    assert per_year[2022][2] == 1  # w2
    assert per_year[2021][6] == 4  # facts of 2021
    assert per_year[2022][6] == 2

    about = list(book["about"].iter_rows(values_only=True))
    assert about[0] == ("topic", "description")
    assert any("¦" in (r[1] or "") for r in about[1:])


@requires_db
async def test_references_xlsx_with_dois(cited_api, client, db):  # noqa: F811
    ut = cited_api
    w1 = await db.get(Work, (ut.id, "w1"))
    w1.doi_normalized = "10.1/citing-w1"
    await db.commit()
    await _give_citing_journals(db, ut)
    resp = await client.post(
        "/api/v1/ut/cited/references.xlsx?cy=2021-2022",
        json={
            "dois": [
                "HTTPS://DOI.ORG/10.1/Citing-W1",  # normalises, has facts
                "10.9999/unknown",
                "10.9999/other",
            ]
        },
    )
    assert resp.status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(resp.content))
    assert book.sheetnames == [
        "references",
        "per_doi",
        "citing_journals",
        "unmatched",
        "coverage",
        "about",
    ]
    unmatched = {r[0]: r[1] for r in list(book["unmatched"].iter_rows(values_only=True))[1:]}
    assert unmatched == {
        "10.9999/unknown": "not_in_pure",
        "10.9999/other": "not_in_pure",
    }
    refs = list(book["references"].iter_rows(values_only=True))
    assert len(refs) - 1 == 2  # w1's two facts only
    assert {r[1] for r in refs[1:]} == {"w1"}
    assert {(r[5], r[6]) for r in refs[1:]} == {("Journal A", ISSN_A)}
    per_doi = list(book["per_doi"].iter_rows(values_only=True))
    assert len(per_doi) - 1 == 1
    assert per_doi[1][5:7] == ("Journal A", ISSN_A)
    citing = list(book["citing_journals"].iter_rows(values_only=True))[1:]
    assert [(r[0], r[1], r[2], r[3]) for r in citing] == [("Journal A", ISSN_A, 1, 2)]


@requires_db
async def test_match_statuses(cited_api, client, db):  # noqa: F811
    ut = cited_api
    run_id = (await db.execute(select(HarvestRun.id).limit(1))).scalar()
    w1 = await db.get(Work, (ut.id, "w1"))
    w1.doi_normalized = "10.1/citing-w1"
    db.add_all(
        [
            # In Pure with a DOI, never matched to OpenAlex.
            Work(
                institution_id=ut.id,
                pure_uuid="w4",
                doi_normalized="10.1/unmatched-work",
                title="Unmatched work",
                norm_title="unmatched work",
                year=2021,
                work_type="article",
                first_seen_run=run_id,
                last_seen_run=run_id,
            ),
            # OpenAlex-matched, reference list fetched but empty.
            Work(
                institution_id=ut.id,
                pure_uuid="w5",
                doi_normalized="10.1/empty-refs",
                title="Empty refs work",
                norm_title="empty refs work",
                year=2022,
                work_type="article",
                first_seen_run=run_id,
                last_seen_run=run_id,
            ),
        ]
    )
    await db.commit()
    # The pure_uuid FK to works is DB-side only, so flush the works first.
    db.add(
        CitingWorkRef(
            institution_id=ut.id,
            w_id="W5",
            pure_uuid="w5",
            citing_year=2022,
            status="ok",
            refs_count=0,
        )
    )
    await db.commit()
    resp = await client.post(
        "/api/v1/ut/cited/citing/match?cy=2021-2022",
        json={
            "dois": [
                "10.1/citing-w1",
                "10.9999/unknown",
                "10.1/unmatched-work",
                "10.1/empty-refs",
            ]
        },
    )
    assert resp.status_code == 200
    rows = {r["doi"]: r for r in resp.json()["rows"]}
    assert rows["10.1/citing-w1"]["status"] == "ok"
    assert rows["10.1/citing-w1"]["pure_uuid"] == "w1"
    assert rows["10.9999/unknown"]["status"] == "not_in_pure"
    assert rows["10.1/unmatched-work"]["status"] == "no_openalex_match"
    assert rows["10.1/empty-refs"]["status"] == "no_references"


@requires_db
async def test_match_outside_filters(cited_api, client, db):  # noqa: F811
    ut = cited_api
    w1 = await db.get(Work, (ut.id, "w1"))
    w1.doi_normalized = "10.1/citing-w1"
    await db.commit()
    # Restricting the filters to 2022 pushes w1's 2021 facts outside.
    resp = await client.post(
        "/api/v1/ut/cited/citing/match?cy=2022",
        json={"dois": ["10.1/citing-w1"]},
    )
    assert resp.json()["rows"][0]["status"] == "outside_filters"


@requires_db
async def test_references_csv(cited_api, client):  # noqa: F811
    resp = await client.get("/api/v1/ut/cited/references.csv")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    lines = resp.text.strip().split("\n")
    assert lines[0].startswith(
        "citing_doi,citing_pure_uuid,citing_title,citing_year,citing_type,"
        "citing_journal_title,citing_issn_l"
    )
    assert len(lines) - 1 == 6


@requires_db
async def test_export_too_large(cited_api, client, db, monkeypatch):  # noqa: F811
    """Past EXPORT_MAX_REFERENCES every export route answers 413 with the
    counts instead of building; a selection under the cap still exports."""
    from journal_browser.services.cited import references

    ut = cited_api
    for name in ("w1", "w2", "w3"):
        (await db.get(Work, (ut.id, name))).doi_normalized = f"10.1/{name}"
    await db.commit()
    monkeypatch.setattr(references, "EXPORT_MAX_REFERENCES", 5)
    expected = {
        "detail": {
            "message": "The selection holds more references than one export",
            "count": 6,
            "limit": 5,
        }
    }
    resps = [
        await client.get("/api/v1/ut/cited/references.xlsx"),
        await client.get("/api/v1/ut/cited/references.csv"),
        await client.post(
            "/api/v1/ut/cited/references.xlsx",
            json={"dois": ["10.1/w1", "10.1/w2", "10.1/w3"]},
        ),
    ]
    assert [(r.status_code, r.json()) for r in resps] == [(413, expected)] * 3
    under = await client.get("/api/v1/ut/cited/references.xlsx?cy=2021")  # 4 references
    assert under.status_code == 200


@requires_db
async def test_export_csv_cap_and_xlsx_cached_media_type(cited_api, client, monkeypatch):  # noqa: F811
    """CSV uses EXPORT_MAX_CSV_REFERENCES while Excel keeps EXPORT_MAX_REFERENCES,
    and a cached Excel download keeps the spreadsheetml Content-Type."""
    from journal_browser.services.cited import references

    monkeypatch.setattr(references, "EXPORT_MAX_CSV_REFERENCES", 5)
    csv_resp = await client.get("/api/v1/ut/cited/references.csv?cy=2021-2022")
    assert csv_resp.status_code == 413
    assert csv_resp.json()["detail"]["limit"] == 5

    r1 = await client.get("/api/v1/ut/cited/references.xlsx?cy=2021-2022")
    assert r1.status_code == 200
    assert "spreadsheetml" in r1.headers["content-type"]
    r2 = await client.get("/api/v1/ut/cited/references.xlsx?cy=2021-2022")
    assert r2.status_code == 200
    assert "spreadsheetml" in r2.headers["content-type"]


@requires_db
async def test_coverage_endpoint(cited_api, client):  # noqa: F811
    resp = await client.get("/api/v1/ut/cited/coverage?cy=2021-2022")
    assert resp.status_code == 200
    per_year = {r["year"]: r for r in resp.json()["rows"]}
    assert per_year[2021]["pure_works"] == 2
    assert per_year[2021]["openalex_matched"] == 2
    assert per_year[2021]["references"] == 4
    assert per_year[2021]["faculty"] is None
    assert per_year[2022]["with_references"] == 1  # w2


@requires_db
async def test_coverage_per_faculty(cited_api, client):  # noqa: F811
    resp = await client.get("/api/v1/ut/cited/coverage?cy=2021-2022&units=Science&level=faculty")
    rows = {(r["faculty"], r["year"]): r for r in resp.json()["rows"]}
    assert rows[("Science", 2021)]["pure_works"] == 2
    assert rows[("Science", 2021)]["references"] == 4
    assert all(r["faculty"] == "Science" for r in resp.json()["rows"])


def test_per_doi_truncation():
    from journal_browser.services.cited.references import CELL_MAX, DELIM, _PerDoiGroup

    group = _PerDoiGroup()
    long_title = "J" * 20000
    row = [None, "w1", None, 2021, None, None, "W1", None, None, long_title, "1111-1111"]
    group.add(row, (None, None), (None, None))
    row2 = list(row)
    row2[5], row2[7] = "W2", "W2"
    cell = group.as_row()[11]
    assert cell == f"{long_title} [1111-1111]"
    assert group.truncated is False
    group.add(row2, (None, None), (None, None))  # two 20k entries cannot share one cell
    assert group.truncated is True
    out = group.as_row()
    assert out[9] == 2  # n_references counts truncated entries too
    assert out[10] == 2  # n_with_journal
    cell = out[11]
    assert len(cell) <= CELL_MAX
    assert DELIM not in cell  # whole entries only: the second never joined


def test_xlsx_shared_strings(tmp_path):
    """A cell text that repeats is stored once and referenced by index,
    a _Unique text stays out of that table, an empty text leaves the cell
    out, and a reader sees the values."""
    from journal_browser.services.cited.references import _Unique, _XlsxWriter

    path = tmp_path / "book.xlsx"
    book = _XlsxWriter(str(path))
    book.add_sheet("s")
    book.row(["Journal A", "", 2021])
    book.row(["Journal A", _Unique("W1"), 2021])
    book.close()

    rows = list(openpyxl.load_workbook(path)["s"].iter_rows(values_only=True))
    assert rows == [("Journal A", None, 2021), ("Journal A", "W1", 2021)]
    with zipfile.ZipFile(path) as zf:
        shared = zf.read("xl/sharedStrings.xml").decode()
        sheet = zf.read("xl/worksheets/sheet1.xml").decode()
    assert 'uniqueCount="1"' in shared  # "Journal A" only
    assert "W1" not in shared
    assert sheet.count(' t="s"') == 2 and 't="inlineStr"' in sheet
    assert 'r="B1"' not in sheet


@requires_db
async def test_coverage_endpoint_cached_hit(cited_api, client):  # noqa: F811
    """The cached second call must return the same document, not its rows
    list (a ResponseValidationError regression)."""
    r1 = await client.get("/api/v1/ut/cited/coverage?cy=2021-2022")
    assert r1.status_code == 200
    r2 = await client.get("/api/v1/ut/cited/coverage?cy=2021-2022")
    assert r2.status_code == 200
    assert r2.json() == r1.json()
    assert {r["year"] for r in r2.json()["rows"]} == {2021, 2022}


@requires_db
async def test_citing_journals(cited_api, client, db):  # noqa: F811
    """One row per journal of the citing works; the rows add up to the
    filtered works and references."""
    await _give_citing_journals(db, cited_api)
    resp = await client.get("/api/v1/ut/cited/citing-journals?cy=2021-2022")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 3
    assert [(r["title"], r["issn_l"]) for r in data["rows"]] == [
        ("Journal A", ISSN_A),
        ("Journal B", ISSN_B),
        ("NeurIPS Proceedings", None),  # venue name, no journal ISSN-L
    ]
    w1, w2, w3 = data["rows"]
    assert (w1["citing_works"], w1["references"], w1["references_per_work"]) == (1, 2, 2.0)
    assert w1["cited_journals"] == 2  # Journal A and Journal B
    assert w1["read_covered_share"] == 0.5  # C2 only
    assert (w2["cited_journals"], w2["read_covered_share"]) == (1, 0.0)
    # w3 cites C2 (Journal B, read-covered) and C4 (no journal: not counted).
    assert (w3["cited_journals"], w3["read_covered_share"]) == (1, 0.5)
    assert sum(r["citing_works"] for r in data["rows"]) == 3
    assert sum(r["references"] for r in data["rows"]) == 6

    resp = await client.get("/api/v1/ut/cited/citing-journals.csv?cy=2021-2022")
    assert resp.status_code == 200
    lines = resp.text.strip().split("\n")
    assert lines[0] == (
        "journal_title,issn_l,citing_works,references,references_per_work,cited_journals,"
        "read_covered_share"
    )
    assert lines[1] == f"Journal A,{ISSN_A},1,2,2.0,2,0.5"
    assert lines[-1] == "NeurIPS Proceedings,,1,2,2.0,1,0.5"


@requires_db
async def test_citing_journal_columns(cited_api, client, db):  # noqa: F811
    """The citing work's journal title and ISSN-L travel with every
    reference row and with the citing list."""
    await _give_citing_journals(db, cited_api)
    resp = await client.get("/api/v1/ut/cited/citing")
    rows = {r["pure_uuid"]: r for r in resp.json()["rows"]}
    assert (rows["w1"]["journal_title"], rows["w1"]["issn_l"]) == ("Journal A", ISSN_A)
    assert (rows["w2"]["journal_title"], rows["w2"]["issn_l"]) == ("Journal B", ISSN_B)
    assert (rows["w3"]["journal_title"], rows["w3"]["issn_l"]) == ("NeurIPS Proceedings", None)

    resp = await client.get("/api/v1/ut/cited/references.csv?cy=2021-2022")
    assert resp.status_code == 200
    records = list(csv.reader(io.StringIO(resp.text)))
    assert records[0][5:7] == ["citing_journal_title", "citing_issn_l"]
    assert {r[1]: (r[5], r[6]) for r in records[1:]} == {
        "w1": ("Journal A", ISSN_A),
        "w2": ("Journal B", ISSN_B),
        "w3": ("NeurIPS Proceedings", ""),
    }


def test_xlsx_rows_batch_matches_row(tmp_path):
    """_XlsxWriter.rows writes identical sheet XML and shared strings to row."""
    from journal_browser.services.cited.references import _Unique, _XlsxWriter

    batch = [
        ["Journal A", "", 2021],
        ["Journal A", _Unique("W1"), 2021],
        ["Journal B", _Unique("W2"), 2022],
    ]
    p_single = tmp_path / "single.xlsx"
    b1 = _XlsxWriter(str(p_single))
    b1.add_sheet("s")
    for r in batch:
        b1.row(r)
    b1.close()

    p_batch = tmp_path / "batch.xlsx"
    b2 = _XlsxWriter(str(p_batch))
    b2.add_sheet("s")
    b2.rows(batch)
    b2.close()

    with zipfile.ZipFile(p_single) as z1, zipfile.ZipFile(p_batch) as z2:
        assert z1.namelist() == z2.namelist()
        for name in z1.namelist():
            assert z1.read(name) == z2.read(name)


async def test_xlsx_build_and_stream_keeps_event_loop_responsive(tmp_path, monkeypatch):
    """Building a multi-thousand-row workbook via _build_xlsx and streaming it
    via _xlsx_response offloads blocking work so a 10 ms event-loop probe
    experiences low lag and no temp file leaks."""
    from journal_browser.services.cited import references
    from journal_browser.services.cited.filters import CitedFilters

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    total_rows = 10_000
    partition_size = 500
    sample_partitions = [
        [
            (
                (
                    f"10.1000/citing-{i // 10}",
                    f"w-{i // 10}",
                    f"Citing work title {i // 10}",
                    2022,
                    "article",
                    f"W{100000 + i}",
                    f"10.1000/cited-{i}",
                    f"Cited paper title number {i} with shared words",
                    2020,
                    f"Journal {i % 50}",
                    f"{1000 + (i % 50):04d}-{2000 + (i % 50):04d}",
                    "journal",
                    f"Publisher {i % 10}",
                    "gold",
                    None,
                    None,
                ),
                ("Faculty A", "Group 1"),
                ("Citing Journal", "1111-2222"),
            )
            for i in range(start, min(start + partition_size, total_rows))
        ]
        for start in range(0, total_rows, partition_size)
    ]

    async def _fake_name_maps(_session, _institution):
        return {}, {}

    async def _fake_empty_map(_session, _institution):
        return {}

    async def _fake_stream(_session, _stmt, _names, _journals, sink):
        for part in sample_partitions:
            await asyncio.sleep(0)
            await sink(part)

    async def _fake_citing_journals(_session, _institution, _filters, _dois):
        return []

    async def _fake_coverage(_session, _institution, _filters):
        return SimpleNamespace(rows=[])

    monkeypatch.setattr(references, "_name_maps", _fake_name_maps)
    monkeypatch.setattr(references, "_faculty_map", _fake_empty_map)
    monkeypatch.setattr(references, "_journal_map", _fake_empty_map)
    monkeypatch.setattr(references, "_references_stmt", lambda *_args: None)
    monkeypatch.setattr(references, "_stream_reference_rows", _fake_stream)
    monkeypatch.setattr(references, "_citing_journal_rows", _fake_citing_journals)
    monkeypatch.setattr(references, "coverage_rows", _fake_coverage)

    lags_ms: list[float] = []
    stop = asyncio.Event()

    async def _probe() -> None:
        interval = 0.01
        while not stop.is_set():
            t0 = time.perf_counter()
            await asyncio.sleep(interval)
            lag = (time.perf_counter() - t0 - interval) * 1000.0
            lags_ms.append(max(0.0, lag))

    inst: Any = SimpleNamespace(id=1, code="ut")
    session: Any = None
    filters = CitedFilters(year_range=(2021, 2022))

    probe_task = asyncio.create_task(_probe())
    try:
        path = await references._build_xlsx(session, inst, filters, None)
        resp = references._xlsx_response("ut-references.xlsx", path)
        chunks = [chunk async for chunk in resp.body_iterator]
    finally:
        stop.set()
        await probe_task

    assert list(tmp_path.iterdir()) == []
    assert lags_ms, "probe should record ticks during build and streaming"
    ordered = sorted(lags_ms)
    p95 = ordered[int(0.95 * (len(ordered) - 1))]
    assert p95 < 50.0, f"p95 event-loop lag too high: {p95:.1f} ms"

    payload = b"".join(c.encode() if isinstance(c, str) else bytes(c) for c in chunks)
    book = openpyxl.load_workbook(io.BytesIO(payload), read_only=True)
    try:
        assert book.sheetnames == ["references", "per_doi", "citing_journals", "coverage", "about"]
        ref_count = sum(1 for _ in book["references"].iter_rows(values_only=True)) - 1
        assert ref_count == total_rows
    finally:
        book.close()


async def test_xlsx_response_cleans_up_on_early_disconnect(tmp_path):
    """Closing the _xlsx_response body iterator early still closes the handle
    and unlinks the temp workbook."""
    from journal_browser.services.cited.references import _xlsx_response

    path = tmp_path / "disconnect.xlsx"
    path.write_bytes(b"x" * (2 * 1024 * 1024 + 128))
    resp = _xlsx_response("ut-references.xlsx", str(path))
    iterator: Any = resp.body_iterator
    first = await anext(iterator)
    assert len(first) == 1024 * 1024
    await iterator.aclose()
    assert not path.exists()


async def test_build_xlsx_cleans_up_on_cancellation(tmp_path, monkeypatch):
    """Cancelling _build_xlsx mid-build aborts the writer and removes the temp file."""
    from journal_browser.services.cited import references
    from journal_browser.services.cited.filters import CitedFilters

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    async def _fake_name_maps(_session, _institution):
        return {}, {}

    async def _fake_empty_map(_session, _institution):
        return {}

    started = asyncio.Event()

    async def _hanging_stream(_session, _stmt, _names, _journals, _sink):
        started.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(references, "_name_maps", _fake_name_maps)
    monkeypatch.setattr(references, "_faculty_map", _fake_empty_map)
    monkeypatch.setattr(references, "_journal_map", _fake_empty_map)
    monkeypatch.setattr(references, "_references_stmt", lambda *_args: None)
    monkeypatch.setattr(references, "_stream_reference_rows", _hanging_stream)

    inst: Any = SimpleNamespace(id=1, code="ut")
    session: Any = None
    filters = CitedFilters(year_range=(2021, 2022))

    task = asyncio.create_task(references._build_xlsx(session, inst, filters, None))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert list(tmp_path.iterdir()) == []
