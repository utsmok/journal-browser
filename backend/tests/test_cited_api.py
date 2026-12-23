"""Cited-works API tests: flag gating, summary, publisher list and drawer,
trend, age, journals, works, and the CSV exports — every number asserted
on the JSON the endpoints return for a small seeded scenario.

Scenario (institution ut, window 2020+, citing years 2021/2022):
  w1 2021 author a1 (Science) cites C1 (gold, P1, Journal A, deal) and C2 (closed, P2, Journal B)
  w2 2022 author a2 (Health)  cites C1 and C3 (green, P1 via imprint P9, Journal A)
  w3 2021 author a3 (Science) cites C4 (own work, no publisher, no source) and C2
  w0 2019 sits below the cited-works window (coverage counts it out).
"""

from datetime import datetime

import pytest
from sqlalchemy import select, text

from conftest import journal_factory, requires_db
from journal_browser.config import get_settings, reset_settings_cache
from journal_browser.harvest.cited_works import _PROJECT_ROLLUP_SQL
from journal_browser.models import (
    NO_PUBLISHER_ID,
    Author,
    AuthorWork,
    CitedReferenceFact,
    CitedWork,
    CitedWorkUnit,
    CitingWorkRef,
    Deal,
    DealInstitution,
    DealJournal,
    HarvestRun,
    OpenalexPublisher,
    Publisher,
    Work,
    WorkIdentity,
    WorkReference,
)
from journal_browser.services.cited.common import _smooth
from journal_browser.services.csv_export import csv_cells, csv_safe

P1, P2, P9 = "P1111111111", "P2222222222", "P9999999999"
C1, C2, C3, C4 = "W1000000000", "W2000000000", "W3000000000", "W4000000000"
S1, S2 = "S1111111111", "S2222222222"
ISSN_A, ISSN_B = "1111-1111", "2222-2222"


def _cited(w_id, **kw):
    base = {
        "w_id": w_id,
        "status": "ok",
        "fetched_at": datetime(2026, 1, 1),
        "work_type": "article",
        "language": "en",
        "source_type": "journal",
        "is_retracted": False,
        "is_paratext": False,
        "cited_by_count": 10,
    }
    base.update(kw)
    return CitedWork(**base)


async def _rebuild_rollup(db, iid: int) -> None:
    await db.execute(
        text("DELETE FROM cited_reference_rollup WHERE institution_id = :iid"),
        {"iid": iid},
    )
    await db.execute(_PROJECT_ROLLUP_SQL, {"iid": iid})


def _fact(
    institution_id,
    pure,
    cited_w,
    citing_year,
    pub_year=None,
    *,
    age=None,
    own=False,
    deal_id=None,
    **kw,
):
    return CitedReferenceFact(
        institution_id=institution_id,
        pure_uuid=pure,
        cited_w_id=cited_w,
        citing_year=citing_year,
        age_years=citing_year - pub_year if pub_year else age,
        cited_is_own=own,
        deal_id=deal_id,
        publication_year=pub_year,
        is_retracted=False,
        is_paratext=False,
        **kw,
    )


@pytest.fixture
async def cited_api(client, db, institution_factory, monkeypatch):
    """ut with the scenario above and the cited-works flag switched on."""
    ut = await institution_factory(code="ut", data_window_start=2020)
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()

    def work(n: str, year: int) -> Work:
        return Work(
            institution_id=ut.id,
            pure_uuid=n,
            title=f"Citing {n}",
            norm_title=f"citing {n}",
            year=year,
            work_type="article",
            first_seen_run=run.id,
            last_seen_run=run.id,
        )

    db.add_all([work("w0", 2019), work("w1", 2021), work("w2", 2022), work("w3", 2021)])
    db.add(
        WorkIdentity(
            institution_id=ut.id,
            source="openalex",
            source_pk="W1",
            work_id="w1",
            matched_by="doi",
            status="confirmed",
        )
    )
    db.add_all(
        [
            Author(
                institution_id=ut.id,
                pure_uuid="a1",
                name="A One",
                faculty="Science",
                confirmed=True,
            ),
            Author(
                institution_id=ut.id, pure_uuid="a2", name="A Two", faculty="Health", confirmed=True
            ),
            Author(
                institution_id=ut.id,
                pure_uuid="a3",
                name="A Three",
                faculty="Science",
                confirmed=True,
            ),
        ]
    )
    await db.flush()
    db.add_all(
        [
            AuthorWork(institution_id=ut.id, author_pure_uuid="a1", work_pure_uuid="w1"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a2", work_pure_uuid="w2"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a3", work_pure_uuid="w3"),
        ]
    )
    # Cited-unit rows replacing the old author-profile unit filter path.
    db.add_all(
        [
            CitedWorkUnit(institution_id=ut.id, pure_uuid="w1", level="faculty", unit="Science"),
            CitedWorkUnit(institution_id=ut.id, pure_uuid="w2", level="faculty", unit="Health"),
            CitedWorkUnit(institution_id=ut.id, pure_uuid="w3", level="faculty", unit="Science"),
        ]
    )

    pub_a = Publisher(name="Deal Publisher A")
    db.add(pub_a)
    await db.flush()
    deal = Deal(
        publisher_id=pub_a.id,
        consortium="UNL",
        status="current",
        start_year=2020,
        end_year=2026,
    )
    db.add(deal)
    await db.flush()
    db.add(
        DealJournal(
            deal_id=deal.id,
            issn=ISSN_A,
            issn_l=ISSN_A,
            journal_name="Journal A",
            source="jct",
        )
    )
    db.add(DealInstitution(deal_id=deal.id, institution_id=ut.id))

    db.add_all(
        [
            OpenalexPublisher(
                openalex_id=P1,
                display_name="Alpha Publishers",
                lineage=[P1],
                canonical_id=P1,
                canonical_name="Alpha Publishers",
            ),
            OpenalexPublisher(
                openalex_id=P2,
                display_name="Beta Books",
                lineage=[P2],
                canonical_id=P2,
                canonical_name="Beta Books",
            ),
            OpenalexPublisher(
                openalex_id=P9,
                display_name="Imprint Nine",
                lineage=[P9, P1],
                canonical_id=P1,
                canonical_name="Alpha Publishers",
            ),
        ]
    )
    db.add(journal_factory(ISSN_A, openalex_id=S1, title="Journal A"))
    db.add_all(
        [
            _cited(
                C1,
                doi_normalized="10.1/cited-one",
                title="Cited One",
                publication_year=2015,
                source_id=S1,
                source_name="Journal A",
                source_issn_l=ISSN_A,
                journal_issn_l=ISSN_A,
                host_org_id=P1,
                host_org_name="Alpha Publishers",
                top_publisher_id=P1,
                top_publisher_name="Alpha Publishers",
                is_oa=True,
                oa_status="gold",
                oa_url="https://oa.example/1",
                best_oa_license="cc-by",
                primary_license="cc-by",
                cited_by_count=100,
                field="Physics",
            ),
            _cited(
                C2,
                doi_normalized="10.1/cited-two",
                title="Cited Two",
                publication_year=2018,
                source_id=S2,
                source_name="Journal B",
                source_issn_l=ISSN_B,
                journal_issn_l=ISSN_B,
                top_publisher_id=P2,
                top_publisher_name="Beta Books",
                oa_status="closed",
                cited_by_count=50,
                field="Chemistry",
            ),
            _cited(
                C3,
                title="Cited Three",
                publication_year=2010,
                source_id=S1,
                source_name="Journal A",
                source_issn_l=ISSN_A,
                journal_issn_l=ISSN_A,
                host_org_id=P9,
                host_org_name="Imprint Nine",
                top_publisher_id=P1,
                top_publisher_name="Alpha Publishers",
                oa_status="green",
                cited_by_count=10,
                field="Physics",
            ),
            _cited(
                C4,
                title="Own Earlier Work",
                publication_year=None,
                oa_status="closed",
                cited_by_count=None,
            ),
        ]
    )
    await db.flush()
    db.add_all(
        [
            # w1 cites C1 (deal-covered) and C2; w2 cites C1 and C3;
            # w3 cites its own C4 (no publisher, no year) and C2 again.
            _fact(
                ut.id,
                "w1",
                C1,
                2021,
                2015,
                deal_id=deal.id,
                top_publisher_id=P1,
                host_org_id=P1,
                journal_issn_l=ISSN_A,
                source_id=S1,
                field="Physics",
                best_oa_license="cc-by",
                oa_status="gold",
                work_type="article",
                language="en",
            ),
            _fact(
                ut.id,
                "w1",
                C2,
                2021,
                2018,
                top_publisher_id=P2,
                journal_issn_l=ISSN_B,
                source_id=S2,
                field="Chemistry",
                oa_status="closed",
                work_type="article",
                language="en",
            ),
            _fact(
                ut.id,
                "w2",
                C1,
                2022,
                2015,
                deal_id=deal.id,
                top_publisher_id=P1,
                host_org_id=P1,
                journal_issn_l=ISSN_A,
                source_id=S1,
                field="Physics",
                best_oa_license="cc-by",
                oa_status="gold",
                work_type="article",
                language="en",
            ),
            _fact(
                ut.id,
                "w2",
                C3,
                2022,
                2010,
                top_publisher_id=P1,
                host_org_id=P9,
                journal_issn_l=ISSN_A,
                source_id=S1,
                field="Physics",
                oa_status="green",
                work_type="article",
                language="en",
            ),
            _fact(ut.id, "w3", C4, 2021, own=True, oa_status="closed"),
            _fact(
                ut.id,
                "w3",
                C2,
                2021,
                2018,
                top_publisher_id=P2,
                journal_issn_l=ISSN_B,
                source_id=S2,
                field="Chemistry",
                oa_status="closed",
                work_type="article",
                language="en",
            ),
        ]
    )
    db.add_all(
        [
            CitingWorkRef(
                institution_id=ut.id,
                w_id="W1",
                pure_uuid="w1",
                citing_work_type="article",
                citing_year=2021,
                status="ok",
                refs_count=2,
            ),
            CitingWorkRef(
                institution_id=ut.id,
                w_id="W2",
                pure_uuid="w2",
                citing_work_type="article",
                citing_year=2022,
                status="ok",
                refs_count=2,
            ),
            CitingWorkRef(
                institution_id=ut.id, w_id="W3", pure_uuid="w3", citing_year=2021, status="pending"
            ),
            CitingWorkRef(
                institution_id=ut.id, w_id="W0", pure_uuid="w0", citing_year=2019, status="failed"
            ),
            WorkReference(institution_id=ut.id, pure_uuid="w1", cited_w_id=C1),
            WorkReference(institution_id=ut.id, pure_uuid="w1", cited_w_id=C2),
            WorkReference(institution_id=ut.id, pure_uuid="w2", cited_w_id=C1),
            WorkReference(institution_id=ut.id, pure_uuid="w2", cited_w_id=C3),
            WorkReference(institution_id=ut.id, pure_uuid="w3", cited_w_id=C4),
            WorkReference(institution_id=ut.id, pure_uuid="w3", cited_w_id=C2),
        ]
    )
    await db.flush()
    await _rebuild_rollup(db, ut.id)

    monkeypatch.setenv("JB_ENABLE_CITED_WORKS", "true")
    reset_settings_cache()
    await db.commit()  # the client's requests run in their own session
    yield ut
    monkeypatch.undo()
    reset_settings_cache()


@requires_db
async def test_flag_off_routes_are_404(client, monkeypatch):
    reset_settings_cache()  # no flag: default settings cache may hold one
    for path in (
        "/api/v1/ut/cited",
        "/api/v1/ut/cited/publishers",
        "/api/v1/ut/cited/publishers/P1",
        "/api/v1/ut/cited/publishers.csv",
        "/api/v1/ut/cited/trend",
        "/api/v1/ut/cited/trend.csv",
        "/api/v1/ut/cited/age",
        "/api/v1/ut/cited/age.csv",
        "/api/v1/ut/cited/journals",
        "/api/v1/ut/cited/journals.csv",
        "/api/v1/ut/cited/works",
        "/api/v1/ut/cited/works.csv",
    ):
        assert (await client.get(path)).status_code == 404, path


@requires_db
async def test_flag_off_institutions_false(client):
    reset_settings_cache()
    rows = (await client.get("/api/v1/institutions")).json()
    assert all(row["cited_works_enabled"] is False for row in rows)


@requires_db
async def test_flag_on_institutions_true(client, db, institution_factory, monkeypatch):
    await institution_factory(code="uu", data_window_start=2020)
    monkeypatch.setenv("JB_ENABLE_CITED_WORKS", "true")
    reset_settings_cache()
    await db.commit()
    rows = (await client.get("/api/v1/institutions")).json()
    flags = {row["code"]: row["cited_works_enabled"] for row in rows}
    assert flags["uu"] is True


@requires_db
async def test_summary(cited_api, client):
    data = (await client.get("/api/v1/ut/cited")).json()
    totals = data["totals"]
    assert totals["count"] == 6
    assert totals["needs_access"] == 3  # C2 twice + own C4
    assert totals["in_deal"] == 2
    oa = totals["oa"]
    assert (oa["gold"], oa["green"], oa["closed"]) == (2, 1, 3)
    assert totals["citing_authors"] == 3
    assert totals["publishers"] == 2  # distinct known publishers

    pub = {f["label"]: f["count"] for f in data["facets"]["pub"]}
    assert pub == {"Alpha Publishers": 3, "Beta Books": 2, "Unknown publisher": 1}

    coverage = data["coverage"]
    assert coverage["from_year"] == get_settings().cited_works_from_year
    assert coverage["pure_works"] == 3  # w1, w2, w3 (w0 is below 2020)
    assert coverage["matched_works"] == 1
    assert coverage["citing_works_with_refs"] == 3
    assert coverage["refs_pending"] == 1
    assert coverage["refs_failed"] == 1
    assert coverage["cited_total"] == 4
    assert coverage["cited_fetched"] == 4
    assert coverage["backfill_complete"] is True


@requires_db
async def test_summary_filters(cited_api, client):
    base = "/api/v1/ut/cited"
    assert (await client.get(f"{base}?oa=gold")).json()["totals"]["count"] == 2
    assert (await client.get(f"{base}?pub={P1}&deal=yes")).json()["totals"]["count"] == 2
    assert (await client.get(f"{base}?own=exclude")).json()["totals"]["count"] == 5
    assert (await client.get(f"{base}?py=2015")).json()["totals"]["count"] == 2
    assert (await client.get(f"{base}?age=0-5")).json()["totals"]["count"] == 2
    assert (await client.get(f"{base}?cy=2022")).json()["totals"]["count"] == 2
    assert (await client.get(f"{base}?field=Physics")).json()["totals"]["count"] == 3
    assert (await client.get(f"{base}?level=faculty&units=Science")).json()["totals"]["count"] == 4
    assert (await client.get(f"{base}?unit=authors")).json()["totals"]["count"] == 3
    assert (await client.get(f"{base}?unit=cited")).json()["totals"]["count"] == 4
    assert (await client.get(f"{base}?unit=citing")).json()["totals"]["count"] == 3


@requires_db
async def test_units_facet_authors_unit_counts_the_author_behind_each_pair(cited_api, client):
    """unit=authors counts the distinct authors behind the (work, unit)
    pairs of the citing works, not every author of the institution."""
    data = (await client.get("/api/v1/ut/cited?level=faculty&unit=authors")).json()
    units = {f["label"]: f["count"] for f in data["facets"]["units"]}
    assert units == {"Science": 2, "Health": 1}


@requires_db
async def test_publishers_order_and_numbers(cited_api, client):
    data = (await client.get("/api/v1/ut/cited/publishers")).json()
    assert data["total"] == 3
    rows = {r["publisher_id"]: r for r in data["rows"]}

    # Default sort needs desc: Beta Books first (2 closed refs need access).
    assert data["rows"][0]["publisher_id"] == P2
    alpha, beta, unknown = rows[P1], rows[P2], rows[None]
    assert (beta["references"], beta["needs_access"], beta["in_deal"]) == (2, 2, 0)
    # Alpha's need row is green (f4); the default `need` set is closed only.
    assert (alpha["references"], alpha["needs_access"], alpha["in_deal"]) == (3, 0, 2)
    assert alpha["share"] == pytest.approx(0.5)
    assert alpha["oa"]["gold"] == 2 and alpha["oa"]["green"] == 1
    assert alpha["deal"]["id"] > 0 and alpha["deal"]["end_year"] == 2026
    assert alpha["median_age"] == pytest.approx(7.0)  # ages 6, 7, 12
    assert alpha["trend"]["years"] == [2021, 2022]
    assert alpha["trend"]["values"] == [1.0, 2.0]
    assert alpha["growth"] is None  # two years: growth needs at least three
    assert {i["id"]: i["references"] for i in alpha["imprints"]} == {P1: 2, P9: 1}
    assert unknown["references"] == 1 and unknown["needs_access"] == 1

    by_share = (await client.get("/api/v1/ut/cited/publishers?sort=share")).json()["rows"]
    assert [r["publisher_id"] for r in by_share] == [P1, P2, None]

    by_name = (await client.get("/api/v1/ut/cited/publishers?sort=name&dir=asc")).json()["rows"]
    assert [r["publisher_name"] for r in by_name] == [
        "Alpha Publishers",
        "Beta Books",
        None,
    ]
    # Descending by name still lists the no-publisher row last.
    by_name_desc = (await client.get("/api/v1/ut/cited/publishers?sort=name&dir=desc")).json()
    assert [r["publisher_name"] for r in by_name_desc["rows"]] == [
        "Beta Books",
        "Alpha Publishers",
        None,
    ]


@requires_db
async def test_publishers_unit_cited(cited_api, client):
    rows = (await client.get("/api/v1/ut/cited/publishers?unit=cited&sort=references")).json()[
        "rows"
    ]
    by_pub = {r["publisher_id"]: r["references"] for r in rows}
    assert by_pub == {P1: 2, P2: 1, None: 1}  # distinct cited works per publisher


@requires_db
async def test_authorless_citing_work_counts_in_every_table(cited_api, client, db):
    """w0 has no author_works row. Its references still count in the
    publishers, journals and works tables, which join the authors for
    their breadth columns: an inner join there dropped them while the
    header totals kept them (review 2026-12-02)."""
    ut = cited_api
    db.add(_cited("W5"))
    await db.flush()
    db.add_all(
        [
            _fact(
                ut.id,
                "w0",
                C1,
                2021,
                2015,
                top_publisher_id=P1,
                journal_issn_l=ISSN_A,
                source_id=S1,
                work_type="article",
                language="en",
            ),
            _fact(ut.id, "w0", "W5", 2021, 2015, work_type="article", language="en"),
        ]
    )
    await db.flush()
    await _rebuild_rollup(db, ut.id)
    await db.commit()

    totals = (await client.get("/api/v1/ut/cited")).json()["totals"]
    assert (totals["count"], totals["citing_authors"]) == (8, 3)

    publishers = (await client.get("/api/v1/ut/cited/publishers")).json()
    alpha = next(r for r in publishers["rows"] if r["publisher_id"] == P1)
    assert (alpha["references"], alpha["citing_works"], alpha["citing_authors"]) == (4, 3, 2)
    assert sum(r["references"] for r in publishers["rows"]) == totals["count"]

    journals = (await client.get("/api/v1/ut/cited/journals")).json()["rows"]
    assert next(r for r in journals if r["issn_l"] == ISSN_A)["references"] == 4
    assert sum(r["references"] for r in journals) == totals["count"]

    works = (await client.get("/api/v1/ut/cited/works")).json()
    assert works["total"] == 5  # W5 is cited by w0 alone
    rows = {r["w_id"]: r for r in works["rows"]}
    assert (rows[C1]["citing_works"], rows[C1]["citing_authors"]) == (3, 2)
    assert (rows["W5"]["citing_works"], rows["W5"]["citing_authors"]) == (1, 0)


@requires_db
async def test_publisher_detail(cited_api, client):
    data = (await client.get(f"/api/v1/ut/cited/publishers/{P1}")).json()
    assert data["publisher_name"] == "Alpha Publishers"
    assert data["references"] == 3
    assert data["share"] == pytest.approx(0.5)
    assert data["needs_access"] == 0  # green is not in the default need set
    assert data["in_deal"] == 2 and data["in_deal_share"] == pytest.approx(2 / 3)
    assert data["trend"]["years"] == [2021, 2022]
    assert data["trend"]["parts"]["gold"] == [1, 1]
    assert data["trend"]["parts"]["green"] == [0, 1]
    assert data["trend"]["parts"]["closed"] == [0, 0]

    imprints = {i["id"]: i for i in data["imprints"]}
    assert set(imprints) == {P1, P9}
    assert imprints[P1]["references"] == 2 and imprints[P9]["references"] == 1
    # The P9 imprint keeps the journal its references appeared in.
    assert imprints[P9]["journals"][0]["name"] == "Journal A"

    journals = data["journals"]
    assert len(journals) == 1
    assert journals[0]["source_id"] == S1
    assert journals[0]["references"] == 3
    assert journals[0]["deal"]["end_year"] == 2026

    hist = {b["label"]: b["oa"] for b in data["age_histogram"]}
    assert hist["5-9"]["gold"] == 2  # ages 6 and 7
    assert hist["10-14"]["green"] == 1  # age 12

    faculties = {f["value"]: f["count"] for f in data["faculties"]}
    assert faculties == {"Science": 1, "Health": 2}  # reference counts within P1

    assert data["deals"][0]["id"] > 0
    assert data["deals"][0]["end_year"] == 2026
    assert data["deals"][0]["name"] == "Deal Publisher A"
    assert data["oa"] == {
        "diamond": 0,
        "gold": 2,
        "hybrid": 0,
        "bronze": 0,
        "green": 1,
        "closed": 0,
        "unknown": 0,
    }
    assert data["needs_access_uncovered"] == 0
    assert data["in_read"] == 0

    # P2 has two closed references that need access and are not in a deal,
    # verifying rollup header columns match list-row counts and non-rollup.
    p2_ref = (await client.get(f"/api/v1/ut/cited/publishers/{P2}")).json()
    p2_non_rollup = (await client.get(f"/api/v1/ut/cited/publishers/{P2}?q=Cited")).json()
    assert p2_ref["references"] == 2
    assert p2_ref["in_deal"] == 0
    assert p2_ref["needs_access"] == 2
    assert p2_ref["needs_access_uncovered"] == 2
    assert p2_ref["in_read"] == 0
    assert p2_ref["oa"] == {
        "diamond": 0,
        "gold": 0,
        "hybrid": 0,
        "bronze": 0,
        "green": 0,
        "closed": 2,
        "unknown": 0,
    }
    assert p2_non_rollup["oa"] == p2_ref["oa"]
    assert p2_non_rollup["needs_access_uncovered"] == p2_ref["needs_access_uncovered"]
    assert p2_non_rollup["in_deal"] == p2_ref["in_deal"]


@requires_db
async def test_publisher_detail_unknown_404(cited_api, client):
    assert (await client.get("/api/v1/ut/cited/publishers/P4044044040")).status_code == 404


@requires_db
async def test_publisher_detail_without_publisher(cited_api, client):
    """The drawer behind the "unknown publisher" row loads; a journal
    without an OpenAlex source id groups under "none", as in the journals
    table (the drawer row type requires a string)."""
    data = (await client.get("/api/v1/ut/cited/publishers/none")).json()
    assert data["publisher_id"] is None and data["references"] == 1
    assert [j["source_id"] for j in data["journals"]] == ["none"]


@requires_db
async def test_trend_top_and_measures(cited_api, client):
    data = (await client.get("/api/v1/ut/cited/trend?series=top:2")).json()
    assert data["years"] == [2021, 2022]
    assert [s["id"] for s in data["series"]] == [P1, P2]  # by references desc
    assert [s["values"] for s in data["series"]] == [[1.0, 2.0], [2.0, 0.0]]
    share = data["oa_share"]["parts"]
    assert share["gold"] == pytest.approx([0.25, 0.5])
    assert share["closed"] == pytest.approx([0.75, 0.0])
    assert share["green"] == pytest.approx([0.0, 0.5])

    per1000 = (await client.get("/api/v1/ut/cited/trend?series=top:1&measure=per1000")).json()
    # Denominator: distinct citing works per year (2 in 2021, 1 in 2022).
    assert per1000["series"][0]["values"] == pytest.approx([500.0, 2000.0])

    needs = (await client.get("/api/v1/ut/cited/trend?series=top:2&measure=needs")).json()
    assert [s["values"] for s in needs["series"]] == [[0.0, 0.0], [2.0, 0.0]]

    # green counts as a need only when the `need` filter includes it
    needs = (
        await client.get("/api/v1/ut/cited/trend?series=top:1&measure=needs&need=closed|green")
    ).json()
    assert needs["series"][0]["values"] == [0.0, 1.0]

    smooth = (await client.get("/api/v1/ut/cited/trend?series=top:1&smooth=3")).json()
    assert smooth["series"][0]["values"] == [1.0, 2.0]  # fewer than 3 years


@requires_db
async def test_trend_other_line_and_split(cited_api, client):
    """`other` adds one series for every publisher outside the selection
    and `split` the per-year OA groups of one publisher (plan §4.3)."""
    data = (await client.get("/api/v1/ut/cited/trend?series=top:1&other=1")).json()
    assert [s["id"] for s in data["series"]] == [P1]
    assert data["other"]["id"] == "other" and data["other"]["values"] == [3.0, 0.0]
    assert data["split"] is None
    needs = (await client.get("/api/v1/ut/cited/trend?series=top:1&other=1&measure=needs")).json()
    assert needs["other"]["values"] == [3.0, 0.0]

    split = (await client.get(f"/api/v1/ut/cited/trend?series=top:1&split={P1}")).json()
    assert split["split"]["years"] == [2021, 2022]
    assert split["split"]["parts"]["gold"] == [1, 1]
    assert split["split"]["parts"]["green"] == [0, 1]
    assert split["other"] is None
    unknown = (await client.get("/api/v1/ut/cited/trend?series=top:1&split=none")).json()
    assert unknown["split"]["years"] == [2021] and unknown["split"]["parts"]["closed"] == [1]

    export = await client.get(f"/api/v1/ut/cited/trend.csv?series=top:1&other=1&split={P1}")
    assert "other" in export.text and "split:gold" in export.text


@requires_db
async def test_trend_explicit_series_keeps_order(cited_api, client):
    data = (await client.get(f"/api/v1/ut/cited/trend?series={P1}|{P2}|P999")).json()
    assert [s["id"] for s in data["series"]] == [P1, P2, "P999"]
    assert data["series"][2]["values"] == [0.0, 0.0]  # unknown id stays, at zero


@requires_db
async def test_age(cited_api, client):
    data = (await client.get("/api/v1/ut/cited/age?threshold=10")).json()
    overall = data["overall"]
    assert overall["median"] == pytest.approx(6.0)
    assert overall["p25"] == pytest.approx(3.0)
    assert overall["p75"] == pytest.approx(7.0)
    assert overall["older_share"] == pytest.approx(1 / 5)  # age 12 over 5 refs with known age
    assert overall["window_closed_share"] == pytest.approx(0.5)  # 2 closed of 4 <=10

    hist = {b["label"]: (b["max_age"], b["oa"]) for b in data["histogram"]}
    assert len(data["histogram"]) == 31  # "0".."29" plus "30+"
    assert hist["3"][1]["closed"] == 2
    assert hist["6"][1]["gold"] == 1
    assert hist["12"][1]["green"] == 1
    assert hist["30+"][0] is None

    heat = data["heatmap"]
    assert heat["y_years"] == [2021, 2022]
    assert heat["x_years"][0] == 1990
    cells = dict(zip(heat["y_years"], heat["cells"], strict=True))
    year_2021 = cells[2021]
    assert year_2021[2015 - 1990] == 1  # C1
    assert year_2021[2018 - 1990] == 2  # C2 twice
    assert cells[2022][2015 - 1990] == 1
    assert cells[2022][2010 - 1990] == 1

    pubs = {p["publisher_id"]: p for p in data["publishers"]}
    assert set(pubs) == {P1, P2}  # the unknown publisher is not ranked
    assert pubs[P1]["references"] == 3
    assert pubs[P1]["median"] == pytest.approx(7.0)
    assert pubs[P1]["older_share"] == pytest.approx(1 / 3)
    assert pubs[P1]["window_closed_share"] == 0.0
    assert pubs[P2]["window_closed_share"] == pytest.approx(1.0)


@requires_db
async def test_journals(cited_api, client):
    data = (await client.get("/api/v1/ut/cited/journals?sort=needs")).json()
    assert data["total"] == 3
    s2, none, s1 = data["rows"]  # needs desc, unknown source ranks naturally on numeric sorts
    assert (s2["name"], s2["in_app"], s2["needs_access"]) == ("Journal B", False, 2)
    assert none["source_id"] == "none" and none["needs_access"] == 1
    assert (s1["issn_l"], s1["in_app"]) == (ISSN_A, True)
    assert (s1["citing_works"], s2["citing_works"], none["citing_works"]) == (2, 2, 1)
    assert s1["deal"]["end_year"] == 2026
    assert s1["trend"]["years"] == [2021, 2022]
    assert s1["trend"]["values"] == [1.0, 2.0]  # f1 in 2021; f3 + f4 in 2022
    assert none["source_id"] == "none"
    assert (none["references"], none["needs_access"]) == (1, 1)

    by_breadth = (await client.get("/api/v1/ut/cited/journals?sort=breadth")).json()["rows"]
    assert [r["references"] for r in by_breadth] == [3, 2, 1]  # distinct citing works
    assert [r["citing_works"] for r in by_breadth] == [2, 2, 1]  # the serialized sort key


@requires_db
async def test_works(cited_api, client):
    data = (await client.get("/api/v1/ut/cited/works")).json()
    assert data["total"] == 4
    assert [r["w_id"] for r in data["rows"]] == [C1, C2, C3, C4]
    one, two, _three, four = data["rows"]
    assert (one["citing_works"], one["citing_authors"], one["is_own"]) == (2, 2, False)
    assert one["oa_status"] == "gold" and one["publisher_id"] == P1
    assert one["publisher_name"] == "Alpha Publishers"
    assert two["source_name"] == "Journal B"
    assert two["citing_works"] == 2
    assert four["is_own"] is True and four["publication_year"] is None
    assert four["publisher_id"] is None

    by_year = (await client.get("/api/v1/ut/cited/works?sort=year")).json()["rows"]
    assert [r["w_id"] for r in by_year] == [C2, C1, C3, C4]  # desc, null last

    by_cited_by = (await client.get("/api/v1/ut/cited/works?sort=cited_by")).json()["rows"]
    assert [r["w_id"] for r in by_cited_by] == [C1, C2, C3, C4]

    by_cited = (await client.get("/api/v1/ut/cited/works?sort=cited")).json()["rows"]
    assert [r["citing_works"] for r in by_cited] == [2, 2, 1, 1]

    own_excluded = (await client.get("/api/v1/ut/cited/works?own=exclude")).json()
    assert own_excluded["total"] == 3

    deal_only = (await client.get("/api/v1/ut/cited/works?deal=yes")).json()
    assert deal_only["total"] == 1 and deal_only["rows"][0]["w_id"] == C1


@requires_db
async def test_csv_exports(cited_api, client):
    r = await client.get("/api/v1/ut/cited/publishers.csv")
    assert r.status_code == 200
    lines = r.text.strip().splitlines()
    assert len(lines) == 4  # header + 3 rows
    assert "publisher_name" in lines[0]

    r = await client.get("/api/v1/ut/cited/journals.csv")
    assert len(r.text.strip().splitlines()) == 4

    r = await client.get("/api/v1/ut/cited/works.csv")
    lines = r.text.strip().splitlines()
    assert len(lines) == 5  # header + 4 works
    assert lines[0].startswith("w_id,doi,title")

    r = await client.get("/api/v1/ut/cited/trend.csv")
    lines = r.text.strip().splitlines()
    assert len(lines) == 3  # header + top:10 (2 publishers here)

    r = await client.get("/api/v1/ut/cited/age.csv")
    assert len(r.text.strip().splitlines()) == 32  # header + 31 buckets


@requires_db
async def test_summary_facet_labels(cited_api, client):
    """Imprint facet labels follow the facet's own value, and no label
    appears twice (review 2026-12-02, P1-8)."""
    data = (await client.get("/api/v1/ut/cited")).json()
    imprints = {f["value"]: f["label"] for f in data["facets"]["imprint"]}
    assert imprints == {P1: "Alpha Publishers", P9: "Imprint Nine", "none": "Unknown imprint"}
    labels = [f["label"] for f in data["facets"]["imprint"]]
    assert len(labels) == len(set(labels))


@requires_db
async def test_publisher_deal_label_counts_references(cited_api, client, db):
    """A publisher row shows the deal that covers the most of its
    references, not the one with the latest end_year (P1-2). Deal 1
    covers Journal A (3 of P1's references, ends 2026); deal 2 covers
    Journal B (1 reference, ends 2027)."""
    ut = cited_api
    pub_a = (
        await db.execute(select(Publisher).where(Publisher.name == "Deal Publisher A"))
    ).scalar_one()
    deal2 = Deal(
        publisher_id=pub_a.id,
        consortium="UNL",
        status="current",
        start_year=2020,
        end_year=2027,
    )
    db.add(deal2)
    await db.flush()
    db.add(
        DealJournal(
            deal_id=deal2.id,
            issn=ISSN_B,
            issn_l=ISSN_B,
            journal_name="Journal B",
            source="jct",
        )
    )
    db.add(DealInstitution(deal_id=deal2.id, institution_id=ut.id))
    db.add(
        _cited(
            "W6000000000",
            title="Cited Six",
            publication_year=2019,
            source_id=S2,
            source_name="Journal B",
            source_issn_l=ISSN_B,
            journal_issn_l=ISSN_B,
            top_publisher_id=P1,
            top_publisher_name="Alpha Publishers",
            oa_status="closed",
            work_type="article",
            language="en",
        )
    )
    await db.flush()
    db.add(
        _fact(
            ut.id,
            "w1",
            "W6000000000",
            2021,
            2019,
            top_publisher_id=P1,
            journal_issn_l=ISSN_B,
            source_id=S2,
            oa_status="closed",
            work_type="article",
            language="en",
        )
    )
    await db.flush()
    await _rebuild_rollup(db, ut.id)
    await db.commit()

    rows = (await client.get("/api/v1/ut/cited/publishers")).json()["rows"]
    alpha = next(r for r in rows if r["publisher_id"] == P1)
    # 3 references sit in the 2026 deal (Journal A), 1 in the 2027 deal.
    assert alpha["deal"]["end_year"] == 2026
    assert alpha["references"] == 4

    # A single journal keeps the latest-end_year rule: Journal B only
    # touches deal 2 either way. It has no journals-table row, so its
    # deal comes from the facts' ISSN.
    journals = (await client.get("/api/v1/ut/cited/journals")).json()["rows"]
    journal_b = next(r for r in journals if r["source_id"] == S2)
    assert journal_b["deal"]["end_year"] == 2027

    # The deal choice counts references in every counting unit. Per cited
    # work both deals tie at one and the later one would win.
    cited = (await client.get("/api/v1/ut/cited/publishers?unit=cited")).json()["rows"]
    alpha = next(r for r in cited if r["publisher_id"] == P1)
    assert alpha["deal"]["end_year"] == 2026


@requires_db
async def test_publishers_page_outside_cached_top(cited_api, client, monkeypatch):
    """Publishers beyond the cached top set get the same enriched row as
    the ones inside it."""
    import importlib

    from journal_browser.services import cache

    service = importlib.import_module("journal_browser.services.cited.publishers")

    whole = (await client.get("/api/v1/ut/cited/publishers?sort=name")).json()["rows"]
    assert len(whole) > 1
    monkeypatch.setattr(service, "TOP_ENRICHED", 1)
    cache.FACET_CACHE.clear()
    split = (await client.get("/api/v1/ut/cited/publishers?sort=name")).json()["rows"]
    assert split == whole


@requires_db
async def test_no_publisher_bundle(cited_api, client, db):
    """Works whose primary source is a repository land in one
    "no-publisher" bundle row with a null name, distinct from the
    unknown-publisher row; its imprint level lists the sources under the
    source display name (shared contract, P1-7)."""
    ut = cited_api
    S3 = "S3333333333"
    db.add(
        _cited(
            "W5000000000",
            title="Preprint Five",
            publication_year=2020,
            source_id=S3,
            source_name="arXiv q-bio",
            top_publisher_id=NO_PUBLISHER_ID,
            host_org_id=S3,
            oa_status="green",
            work_type="article",
            language="en",
        )
    )
    await db.flush()
    db.add(
        _fact(
            ut.id,
            "w2",
            "W5000000000",
            2022,
            2020,
            top_publisher_id=NO_PUBLISHER_ID,
            host_org_id=S3,
            host_org_name="arXiv q-bio",
            source_id=S3,
            oa_status="green",
            # An institution-hosted journal can sit in a deal sheet; the
            # bundle still names no deal.
            journal_issn_l=ISSN_A,
            work_type="article",
            language="en",
        )
    )
    await db.flush()
    await _rebuild_rollup(db, ut.id)
    await db.commit()

    rows = (await client.get("/api/v1/ut/cited/publishers")).json()["rows"]
    bundle = next(r for r in rows if r["publisher_id"] == NO_PUBLISHER_ID)
    assert bundle["publisher_name"] is None
    assert bundle["references"] == 1 and bundle["citing_authors"] == 1
    assert bundle["deal"] is None
    # Unknown metadata stays a separate row under id None.
    assert any(r["publisher_id"] is None for r in rows)

    data = (await client.get(f"/api/v1/ut/cited/publishers/{NO_PUBLISHER_ID}")).json()
    assert data["publisher_id"] == NO_PUBLISHER_ID and data["publisher_name"] is None
    assert data["references"] == 1
    assert [i["id"] for i in data["imprints"]] == [S3]
    assert data["imprints"][0]["name"] == "arXiv q-bio"

    facets = (await client.get("/api/v1/ut/cited")).json()["facets"]
    pub = {f["value"]: f["label"] for f in facets["pub"]}
    assert pub[NO_PUBLISHER_ID] == "No publisher"
    assert pub["none"] == "Unknown publisher"
    imprints = {f["value"]: f["label"] for f in facets["imprint"]}
    assert imprints[S3] == "arXiv q-bio"

    split = (
        await client.get(f"/api/v1/ut/cited/trend?series=top:1&split={NO_PUBLISHER_ID}")
    ).json()
    assert split["split"]["years"] == [2022]
    assert split["split"]["parts"]["green"] == [1]

    series = (await client.get(f"/api/v1/ut/cited/trend?series={NO_PUBLISHER_ID}")).json()
    assert series["series"][0]["id"] == NO_PUBLISHER_ID
    assert series["series"][0]["name"] is None
    assert series["series"][0]["values"] == [0.0, 1.0]

    works = (await client.get("/api/v1/ut/cited/works")).json()["rows"]
    preprint = next(r for r in works if r["w_id"] == "W5000000000")
    assert preprint["publisher_id"] == NO_PUBLISHER_ID and preprint["publisher_name"] is None


@requires_db
async def test_publisher_detail_none_404_without_rows(cited_api, client):
    """/publishers/none answers 404 when no unknown-publisher rows match,
    like every other id (review 2026-12-02, P3). own=exclude removes the
    scenario's only publisher-less reference (the own work C4)."""
    assert (await client.get("/api/v1/ut/cited/publishers/none?own=exclude")).status_code == 404


@requires_db
async def test_works_fetched_filter(cited_api, client, db):
    """fetched=true drops cited works whose metadata was never fetched."""
    ut = cited_api
    db.add(_cited("W7000000000", status="pending"))
    await db.flush()
    db.add(_fact(ut.id, "w2", "W7000000000", 2022, work_type="article", language="en"))
    await db.commit()

    data = (await client.get("/api/v1/ut/cited/works")).json()
    assert data["total"] == 5  # default keeps the unfetched work
    fetched = (await client.get("/api/v1/ut/cited/works?fetched=true")).json()
    assert fetched["total"] == 4
    assert all(r["w_id"] != "W7000000000" for r in fetched["rows"])


@requires_db
async def test_csv_cells_guard_and_bools(cited_api, client):
    """Plain negative numbers keep their sign; formulas stay guarded and
    bools render as true/false (review 2026-12-02, P3)."""
    assert csv_safe("-8") == "-8"
    assert csv_safe("-8.5") == "-8.5"
    assert csv_safe("-totals") == "'-totals"
    assert csv_safe("=1+1") == "'=1+1"
    assert csv_safe("+44") == "'+44"
    assert csv_safe("@x") == "'@x"
    assert csv_cells([True, False]) == ["true", "false"]

    works = await client.get("/api/v1/ut/cited/works.csv")
    lines = works.text.strip().splitlines()
    by_wid = {line.split(",")[0]: line for line in lines[1:]}
    assert by_wid["W1000000000"].endswith(",false,true,,false,100")
    assert by_wid["W4000000000"].endswith(",true,false,,false,")  # C4 is the own work


@requires_db
async def test_smooth_values_are_distinct():
    """smooth 0-3 mean windows 1, 3, 5, 7 (review 2026-12-02, P3: 2 and
    3 produced the same series)."""
    values = [1.0, 2.0, 3.0, 4.0]
    assert _smooth(values, 1) == values
    assert _smooth(values, 3) == [1.5, 2.0, 3.0, 3.5]
    assert _smooth(values, 5) == [2.0, 2.5, 2.5, 3.0]
    assert _smooth(values, 3) != _smooth(values, 5)


@requires_db
async def test_cited_regression_fixes(cited_api, client, db, institution_factory):
    """Multi-institution AuthorWork isolation, unit=authors&units=<faculty>
    filtering across summary/facets/publishers/drawer/age, NO_PUBLISHER_ID
    deal suppression, resolved_w_id counts, and /works?sort=year order."""
    ut = cited_api
    # 1. Another institution sharing work pure_uuid='w1' must not leak into UT.
    other = await institution_factory(code="vu", data_window_start=2020)
    run_id = await db.scalar(select(HarvestRun.id).limit(1))
    db.add(
        Work(
            institution_id=other.id,
            pure_uuid="w1",
            title="VU w1",
            norm_title="vu w1",
            year=2021,
            work_type="article",
            first_seen_run=run_id,
            last_seen_run=run_id,
        )
    )
    db.add(
        Author(
            institution_id=other.id,
            pure_uuid="a_vu",
            name="VU Author",
            faculty="OtherFac",
            confirmed=True,
        )
    )
    await db.flush()
    db.add(AuthorWork(institution_id=other.id, author_pure_uuid="a_vu", work_pure_uuid="w1"))

    # 2. A Health co-author on w1 (a Science work): the units filter now
    # selects works (cited_work_units), so a_co IS counted alongside a1
    # and a3 (3 authors); OtherFac (other institution) still never shows.
    db.add(
        Author(
            institution_id=ut.id,
            pure_uuid="a_co",
            name="Co Health",
            faculty="Health",
            confirmed=True,
        )
    )
    db.add(AuthorWork(institution_id=ut.id, author_pure_uuid="a_co", work_pure_uuid="w1"))

    # 3. NO_PUBLISHER_ID fact carrying a deal-covered journal_issn_l and
    # deal_id must still suppress deals in the NO_PUBLISHER_ID drawer.
    deal_id = await db.scalar(select(Deal.id).limit(1))
    db.add(_cited("W6000000000", publication_year=2020, oa_status="closed", cited_by_count=5))
    await db.flush()
    db.add(
        _fact(
            ut.id,
            "w1",
            "W6000000000",
            2021,
            2020,
            top_publisher_id=NO_PUBLISHER_ID,
            journal_issn_l=ISSN_A,
            deal_id=deal_id,
            oa_status="closed",
            work_type="article",
            language="en",
        )
    )
    await db.flush()
    await _rebuild_rollup(db, ut.id)
    await db.commit()

    sum_sci = (await client.get("/api/v1/ut/cited?unit=authors&units=Science")).json()
    assert sum_sci["totals"]["count"] == 3
    assert sum_sci["totals"]["citing_authors"] == 3
    unit_labels = {f["label"] for f in sum_sci["facets"]["units"]}
    assert "OtherFac" not in unit_labels
    pub_facets = {f["value"]: f["count"] for f in sum_sci["facets"]["pub"]}
    assert pub_facets[P1] == 2  # author count behind the pair: a1 + a_co

    pubs_sci = (await client.get("/api/v1/ut/cited/publishers?unit=authors&units=Science")).json()
    p1_row = next(r for r in pubs_sci["rows"] if r["publisher_id"] == P1)
    assert p1_row["references"] == 2  # (author, ref) pairs: a1 + a_co

    drawer_sci = (
        await client.get(f"/api/v1/ut/cited/publishers/{P1}?unit=authors&units=Science")
    ).json()
    assert drawer_sci["references"] == 2

    age_sci = (await client.get("/api/v1/ut/cited/age?unit=authors&units=Science")).json()
    age_p1 = next(r for r in age_sci["publishers"] if r["publisher_id"] == P1)
    assert age_p1["references"] == 2

    no_pub = (await client.get(f"/api/v1/ut/cited/publishers/{NO_PUBLISHER_ID}")).json()
    assert no_pub["in_deal"] == 0
    assert no_pub["in_deal_share"] == 0.0
    assert no_pub["deals"] == []
    assert all(j["deal"] is None for j in no_pub["journals"])

    works_desc = (await client.get("/api/v1/ut/cited/works?sort=year&dir=desc")).json()["rows"]
    years_desc = [r["publication_year"] for r in works_desc]
    assert years_desc == [2020, 2018, 2015, 2010, None]
    works_asc = (await client.get("/api/v1/ut/cited/works?sort=year&dir=asc")).json()["rows"]
    years_asc = [r["publication_year"] for r in works_asc]
    assert years_asc == [2010, 2015, 2018, 2020, None]


@requires_db
async def test_unit_authors_excludes_unconfirmed(cited_api, client, db):
    """unit=authors must not count unconfirmed/external co-authors on citing works."""
    ut = cited_api
    db.add(
        Author(
            institution_id=ut.id,
            pure_uuid="a-unconf",
            name="External Coauthor",
            confirmed=False,
        )
    )
    await db.flush()
    db.add(AuthorWork(institution_id=ut.id, author_pure_uuid="a-unconf", work_pure_uuid="w1"))
    await db.commit()

    summary = (await client.get("/api/v1/ut/cited?unit=authors")).json()
    pubs = (await client.get("/api/v1/ut/cited/publishers?unit=authors")).json()
    assert summary["totals"]["count"] == 3
    for row in pubs["rows"]:
        assert row["references"] <= summary["totals"]["count"]
        assert row["share"] <= 1.0


@requires_db
@pytest.mark.parametrize("unit", ["references", "cited", "citing", "authors"])
@pytest.mark.parametrize("query", ["", "&cy=2021", "&oa=gold|closed", f"&pub={P1}"])
async def test_totals_equal_a_count_over_the_raw_facts(cited_api, client, db, unit, query):
    """Every unit counts distinct targets per condition, also for an author
    with several citing works in different access states."""
    db.add(AuthorWork(institution_id=cited_api.id, author_pure_uuid="a1", work_pure_uuid="w2"))
    await db.commit()
    authors: dict[str, set[str]] = {}
    for row in await db.scalars(select(AuthorWork)):
        authors.setdefault(row.work_pure_uuid, set()).add(row.author_pure_uuid)
    facts = [
        f
        for f in await db.scalars(select(CitedReferenceFact))
        if (query != "&cy=2021" or f.citing_year == 2021)
        and (not query.startswith("&oa") or f.oa_status in ("gold", "closed"))
        and (not query.startswith("&pub") or f.top_publisher_id == P1)
    ]

    def count(rows) -> int:
        targets: dict[str, set] = {
            "references": {(f.pure_uuid, f.cited_w_id) for f in rows},
            "cited": {f.resolved_w_id or f.cited_w_id for f in rows},
            "citing": {f.pure_uuid for f in rows},
            "authors": {a for f in rows for a in authors.get(f.pure_uuid, ())},
        }
        return len(targets[unit])

    totals = (await client.get(f"/api/v1/ut/cited?unit={unit}{query}")).json()["totals"]
    assert totals["count"] == count(facts) > 0
    assert totals["needs_access"] == count([f for f in facts if f.oa_status == "closed"])
    assert totals["in_deal"] == count([f for f in facts if f.deal_id is not None])
    for status in ("gold", "green", "closed"):
        assert totals["oa"][status] == count([f for f in facts if f.oa_status == status])
    assert totals["cited_works"] == len({f.resolved_w_id or f.cited_w_id for f in facts})
    assert totals["citing_works"] == len({f.pure_uuid for f in facts})
    assert totals["publishers"] == len(
        {f.top_publisher_id for f in facts} - {None, NO_PUBLISHER_ID}
    )


@requires_db
async def test_overhaul_uncovered_and_scenario(cited_api, client):
    """Verify needs_access_covered, needs_access_uncovered, citing_works, and /scenario."""
    summary = (await client.get("/api/v1/ut/cited")).json()
    totals = summary["totals"]
    assert totals["needs_access"] == 3
    assert totals["needs_access_covered"] == 0
    assert totals["needs_access_uncovered"] == 3
    assert totals["needs_access_uncovered_share"] == pytest.approx(0.5)

    pubs = (await client.get("/api/v1/ut/cited/publishers")).json()
    assert pubs["rows"][0]["publisher_id"] == P2
    assert pubs["rows"][0]["needs_access_uncovered"] == 2
    assert pubs["rows"][0]["citing_works"] == 2

    journals = (await client.get("/api/v1/ut/cited/journals")).json()
    assert journals["rows"][0]["source_id"] == S2
    assert journals["rows"][0]["needs_access_uncovered"] == 2
    assert journals["rows"][0]["citing_works"] == 2

    scen = (await client.get("/api/v1/ut/cited/scenario")).json()
    assert scen["total_references"] == 6
    assert scen["total_needs_access"] == 3
    assert len(scen["rows"]) >= 1
    assert scen["rows"][0]["publisher_id"] == P2
    assert scen["rows"][0]["needs_access_uncovered"] <= scen["total_needs_access"]


@requires_db
async def test_works_q_filter_and_fields(cited_api, client):
    """Verify /cited/works?q=... substring filter on title/DOI + in_deal + cited_by_count."""
    by_title = (await client.get("/api/v1/ut/cited/works?q=Cited+One")).json()
    assert by_title["total"] == 1
    row = by_title["rows"][0]
    assert row["w_id"] == C1
    assert row["in_deal"] is True
    assert row["cited_by_count"] == 100

    by_doi = (await client.get("/api/v1/ut/cited/works?q=10.1/cited-two")).json()
    assert by_doi["total"] == 1
    assert by_doi["rows"][0]["w_id"] == C2
    assert by_doi["rows"][0]["in_deal"] is False


@requires_db
async def test_age_negative_bucket_and_threshold(cited_api, client, db):
    """Negative age (citing_year < publication_year) appears in the '<0' bucket."""
    ut = cited_api
    db.add(_cited("W_FUTURE", publication_year=2025))
    await db.flush()
    db.add(
        _fact(
            ut.id,
            "w1",
            "W_FUTURE",
            2021,
            2025,
            top_publisher_id=P1,
            oa_status="closed",
            work_type="article",
            language="en",
        )
    )
    await db.flush()
    await _rebuild_rollup(db, ut.id)
    await db.commit()

    age_data = (await client.get("/api/v1/ut/cited/age?threshold=5")).json()
    buckets = {b["label"]: b["oa"] for b in age_data["histogram"]}
    assert buckets["<0"]["closed"] >= 1
    assert age_data["threshold"] == 5


@requires_db
async def test_rollup_vs_facts_parity(cited_api, client):
    """Rollup-backed query (no non-rollup filter) matches facts-backed query."""
    rollup_summary = (await client.get("/api/v1/ut/cited")).json()
    # Passing py=2000-2030 forces facts-table path while covering all dated works
    facts_summary = (await client.get("/api/v1/ut/cited?cy=2020-2025")).json()
    assert rollup_summary["totals"]["count"] == facts_summary["totals"]["count"]
    assert rollup_summary["totals"]["needs_access"] == facts_summary["totals"]["needs_access"]
