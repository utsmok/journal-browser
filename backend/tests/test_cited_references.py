"""References-export tests: the Marco xlsx/csv endpoints, per-DOI
statuses, and the coverage table — every number asserted on the
scenario seeded by test_cited_api's cited_api fixture (ut 2020+,
citing years 2021/2022, 6 facts)."""

import io

import openpyxl
from sqlalchemy import select

from conftest import requires_db
from journal_browser.models import CitingWorkRef, HarvestRun, Work
from test_cited_api import ISSN_A, cited_api  # noqa: F401


@requires_db
async def test_references_xlsx(cited_api, client, db):  # noqa: F811
    run_id = (await db.execute(select(HarvestRun.id).limit(1))).scalar()
    assert run_id
    resp = await client.get("/api/v1/ut/cited/references.xlsx?cy=2021-2022")
    assert resp.status_code == 200
    assert "spreadsheetml" in resp.headers["content-type"]
    assert resp.headers["content-disposition"].endswith('ut-references.xlsx"')

    book = openpyxl.load_workbook(io.BytesIO(resp.content))
    assert book.sheetnames == ["references", "per_doi", "coverage", "about"]

    refs = list(book["references"].iter_rows(values_only=True))
    assert refs[0] == (
        "citing_doi",
        "citing_pure_uuid",
        "citing_title",
        "citing_year",
        "citing_type",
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
    assert {r[7] for r in w1_rows} == {"W1000000000", "W2000000000"}
    deal_row = next(r for r in w1_rows if r[7] == "W1000000000")
    assert deal_row[11] == "Journal A"  # journal_title
    assert deal_row[12] == ISSN_A
    assert deal_row[16] == "Deal Publisher A"  # publishing_deal
    assert deal_row[17] == ""  # read_access, no read deals seeded
    own_row = next(r for r in by_work["w3"] if r[7] == "W4000000000")
    assert own_row[11] is None  # no journal
    assert own_row[14] in (None, "")  # publisher

    per_doi = list(book["per_doi"].iter_rows(values_only=True))
    assert per_doi[0][:11] == (
        "citing_doi",
        "pure_uuid",
        "title",
        "year",
        "type",
        "faculties",
        "groups",
        "n_references",
        "n_with_journal",
        "journals",
        "truncated",
    )
    rows = {r[1]: r for r in per_doi[1:]}
    assert rows["w1"][7] == 2
    assert rows["w1"][8] == 2
    assert rows["w1"][9] == "Journal A [1111-1111] ¦ Journal B [2222-2222]"
    assert rows["w1"][10] is False
    assert rows["w3"][8] == 1  # C4 has no journal
    assert rows["w3"][9].count("[no source]") == 1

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
    assert "unmatched" in book.sheetnames
    unmatched = {r[0]: r[1] for r in list(book["unmatched"].iter_rows(values_only=True))[1:]}
    assert unmatched == {
        "10.9999/unknown": "not_in_pure",
        "10.9999/other": "not_in_pure",
    }
    refs = list(book["references"].iter_rows(values_only=True))
    assert len(refs) - 1 == 2  # w1's two facts only
    assert {r[1] for r in refs[1:]} == {"w1"}
    per_doi = list(book["per_doi"].iter_rows(values_only=True))
    assert len(per_doi) - 1 == 1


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
    assert lines[0].startswith("citing_doi,citing_pure_uuid,citing_title")
    assert len(lines) - 1 == 6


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
    group.add(row, (None, None))
    row2 = list(row)
    row2[5], row2[7] = "W2", "W2"
    cell = group.as_row()[9]
    assert cell == f"{long_title} [1111-1111]"
    assert group.truncated is False
    group.add(row2, (None, None))  # two 20k entries cannot share one cell
    assert group.truncated is True
    cell = group.as_row()[9]
    assert len(cell) <= CELL_MAX
    assert DELIM not in cell  # whole entries only: the second never joined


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
