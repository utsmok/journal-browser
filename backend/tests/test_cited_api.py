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

from conftest import journal_factory, requires_db
from journal_browser.config import reset_settings_cache
from journal_browser.models import (
    Author,
    AuthorWork,
    CitedReferenceFact,
    CitedWork,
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
                citing_year=2021,
                status="ok",
                refs_count=2,
            ),
            CitingWorkRef(
                institution_id=ut.id,
                w_id="W2",
                pure_uuid="w2",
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
        "/api/v1/ut/cited/trend",
        "/api/v1/ut/cited/age",
        "/api/v1/ut/cited/journals",
        "/api/v1/ut/cited/works",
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
    assert overall["older_share"] == pytest.approx(1 / 6)  # age 12 over all 6 refs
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
    data = (await client.get("/api/v1/ut/cited/journals")).json()
    assert data["total"] == 3
    s2, s1, none = data["rows"]  # needs desc, unknown source last
    assert (s2["name"], s2["in_app"], s2["needs_access"]) == ("Journal B", False, 2)
    assert (s1["issn_l"], s1["in_app"]) == (ISSN_A, True)
    assert s1["deal"]["end_year"] == 2026
    assert s1["trend"]["years"] == [2021, 2022]
    assert s1["trend"]["values"] == [1.0, 2.0]  # f1 in 2021; f3 + f4 in 2022
    assert none["source_id"] == "none" and none["name"] is None
    assert (none["references"], none["needs_access"]) == (1, 1)

    by_breadth = (await client.get("/api/v1/ut/cited/journals?sort=breadth")).json()["rows"]
    assert [r["references"] for r in by_breadth] == [3, 2, 1]  # distinct citing works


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
