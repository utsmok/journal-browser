"""cited-works-v2: kind derivation, work units (incl. fallback), the
agreements and unit-profile endpoints, scenario excluded counts, and the
kind filter."""

import pytest
from sqlalchemy import text

from conftest import requires_db
from journal_browser.queries import CITED_WORK_UNITS_SQL, cited_kind_sql
from journal_browser.services.cache import FACET_CACHE
from test_cited_api import _cited, _fact, _rebuild_rollup, cited_api  # noqa: F401

S1 = "S1111111111"
P1, P2 = "P1111111111", "P2222222222"


async def _rows(db, sql: str, **params):
    res = await db.execute(text(sql), params)
    return [tuple(r) for r in res]


@requires_db
async def test_kind_sql_matrix(cited_api, db):  # noqa: F811
    """cited_kind_sql maps source/work types and the sentinels onto the
    four kinds; a missing publisher is unknown."""
    sql = f"SELECT {cited_kind_sql('c')} FROM (VALUES) AS t"  # placeholder guard
    assert "repository" in sql and "serial" in sql  # sql builds
    cases = [
        (None, "journal", "article", "unknown"),
        ("no-publisher", "journal", "article", "repository"),
        ("P1", "repository", "article", "repository"),
        ("P1", "ebook platform", "chapter", "book"),
        ("P1", "journal", "book", "book"),
        ("P1", "journal", "book-chapter", "book"),
        ("P1", "journal", "reference-entry", "book"),
        ("P1", "conference", "paper", "serial"),
        ("P1", "journal", "article", "serial"),
    ]
    values = ", ".join(
        f"({i}, {'NULL' if p is None else repr(p)}, '{st}'::text, '{wt}'::text)"
        for i, (p, st, wt, _) in enumerate(cases)
    )
    sql = f"""
        SELECT v.rn, {cited_kind_sql("v")}
        FROM (VALUES {values}) AS v(rn, top_publisher_id, source_type, work_type)
        ORDER BY v.rn
    """
    got = await _rows(db, sql)
    assert dict(got) == {i: k for i, (*_, k) in enumerate(cases)}


@requires_db
async def test_work_units_sql_affiliation_and_fallback(cited_api, db):  # noqa: F811
    """Affiliation orgs derive faculty/group/institute units; a work whose
    authors carry no org affiliations falls back to the authors' profile."""
    ut = cited_api
    from journal_browser.models import (
        Author,
        AuthorWork,
        HarvestRun,
        PureOrg,
        PureOrgParent,
        Work,
        WorkPureAuthor,
    )

    db.add_all(
        [
            PureOrg(institution_id=ut.id, uuid="org-fac", name="Faculty of Science and Technology"),
            PureOrg(institution_id=ut.id, uuid="org-grp", name="MINT Group"),
            PureOrg(institution_id=ut.id, uuid="org-inst", name="TechMed", org_type="institute"),
            PureOrg(institution_id=ut.id, uuid="org-root", name="University of Twente"),
            PureOrgParent(
                institution_id=ut.id,
                org_uuid="org-grp",
                parent_uuid="org-fac",
                parent_name="Faculty of Science and Technology",
            ),
            PureOrgParent(
                institution_id=ut.id,
                org_uuid="org-fac",
                parent_uuid="org-root",
                parent_name="University of Twente",
            ),
            PureOrgParent(
                institution_id=ut.id,
                org_uuid="org-inst",
                parent_uuid="org-root",
                parent_name="University of Twente",
            ),
        ]
    )
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    db.add_all(
        [
            Work(
                institution_id=ut.id,
                pure_uuid=w,
                title=f"Citing {w}",
                norm_title=f"citing {w}",
                year=2021,
                work_type="article",
                first_seen_run=run.id,
                last_seen_run=run.id,
            )
            for w in ("w7", "w8", "w9")
        ]
    )
    await db.flush()
    # w9: author with a group affiliation inside Science -> faculty + group.
    # w8: confirmed author without affiliations -> profile fallback.
    # w7: only an institute affiliation -> institute level only.
    db.add_all(
        [
            Author(
                institution_id=ut.id,
                pure_uuid="a9",
                name="A Nine",
                faculty="Science",
                research_group="Profile Grp",
                confirmed=True,
            ),
            Author(
                institution_id=ut.id,
                pure_uuid="a8",
                name="A Eight",
                faculty="Health",
                confirmed=True,
            ),
            Author(
                institution_id=ut.id,
                pure_uuid="a7",
                name="A Seven",
                faculty="Science",
                confirmed=True,
            ),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a9", work_pure_uuid="w9"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a8", work_pure_uuid="w8"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a7", work_pure_uuid="w7"),
            WorkPureAuthor(
                institution_id=ut.id,
                work_pure_uuid="w9",
                person_uuid="p9",
                affiliations=["org-grp"],
            ),
            WorkPureAuthor(
                institution_id=ut.id,
                work_pure_uuid="w7",
                person_uuid="p7",
                affiliations=["org-inst"],
            ),
        ]
    )
    await db.flush()
    await db.execute(
        text("DELETE FROM cited_work_units WHERE institution_id = :iid"), {"iid": ut.id}
    )
    await db.execute(text(CITED_WORK_UNITS_SQL), {"iid": ut.id, "confirmed": True})
    units = set(
        await _rows(
            db,
            "SELECT pure_uuid, level, unit FROM cited_work_units WHERE institution_id = :iid",
            iid=ut.id,
        )
    )
    # The faculty unit is the nearest faculty ancestor, not the group itself.
    assert ("w9", "faculty", "Faculty of Science and Technology") in units
    assert ("w9", "group", "MINT Group") in units
    assert ("w7", "institute", "TechMed") in units
    # The institute reaches only the university root, never a faculty.
    assert ("w7", "group", "TechMed") not in units
    # Fallback: w8's authors have no affiliations, so the profile wins.
    assert ("w8", "faculty", "Health") in units
    assert ("w8", "group", None) not in units  # empty profile values are skipped


@requires_db
async def test_kind_filter_parsing_and_counts(cited_api, client):  # noqa: F811
    """kind is a pipe-joined multi filter; fixture facts have no kind, so
    only `unknown` matches and serial/book/repository return nothing."""
    all_n = (await client.get("/api/v1/ut/cited")).json()["totals"]["count"]
    assert all_n > 0
    assert (await client.get("/api/v1/ut/cited?kind=unknown")).json()["totals"]["count"] == all_n
    assert (await client.get("/api/v1/ut/cited?kind=unknown|serial")).json()["totals"][
        "count"
    ] == all_n
    assert (await client.get("/api/v1/ut/cited?kind=serial")).json()["totals"]["count"] == 0


@requires_db
async def test_scenario_excluded_counts_serial_ranking(cited_api, client, db):  # noqa: F811
    """Ranking rides serial-only uncovered refs; non-serial kinds surface
    in `excluded`. All fixture kinds are NULL -> unknown."""
    FACET_CACHE.clear()
    base = "/api/v1/ut/cited?level=faculty&units=Science"
    data = (await client.get("/api/v1/ut/cited/scenario?level=faculty&units=Science")).json()
    # NULL kinds read unknown: everything uncovered is excluded from the
    # serial-only ranking, and no kind is miscounted.
    total_uncovered = (await client.get(base)).json()["totals"]["needs_access_uncovered"]
    assert data["excluded"]["unknown"] == total_uncovered
    assert data["excluded"]["book"] == 0
    assert data["excluded"]["repository"] == 0
    assert sum(r["needs_access_uncovered"] for r in data["rows"]) == 0
    # The Pareto base counts serial references only; the excluded kinds
    # never inflate it.
    assert data["total_needs_access_uncovered"] == 0
    # Rows rank by uncovered serial refs desc; zero rows may still appear.
    uncovered_list = [r["needs_access_uncovered"] for r in data["rows"]]
    assert uncovered_list == sorted(uncovered_list, reverse=True)


@requires_db
async def test_agreements_served_counts(cited_api, client, db):  # noqa: F811
    """One row per current read deal; served counts only needs-access refs
    the deal covers, with its share of all needs-access refs."""
    from journal_browser.models import ReadDeal, ReadDealRule

    ut = cited_api
    rd = ReadDeal(
        institution_id=ut.id,
        key="ag-deal",
        name="Agreement Deal",
        kind="read_only",
        evidence="budget_list",
    )
    db.add(rd)
    await db.flush()
    db.add(ReadDealRule(read_deal_id=rd.id, rule_type="issn", value="1111-1111"))
    # Mark one closed fact as covered by this read deal.

    await db.execute(
        text(
            "UPDATE cited_reference_facts SET read_deal_id = :rd "
            "WHERE ctid IN (SELECT ctid FROM cited_reference_facts "
            "WHERE oa_status = 'closed' AND read_deal_id IS NULL LIMIT 1)"
        ),
        {"rd": rd.id},
    )
    # Give the covered work two units; unit breadth must not multiply the
    # reference counts.
    await db.execute(
        text(
            "INSERT INTO cited_work_units (institution_id, pure_uuid, level, unit) "
            "SELECT institution_id, pure_uuid, lvl, name FROM cited_reference_facts, "
            "(VALUES ('faculty', 'Breadth Faculty'), ('group', 'Breadth Group')) AS u(lvl, name) "
            "WHERE read_deal_id = :rd ON CONFLICT DO NOTHING"
        ),
        {"rd": rd.id},
    )
    await db.commit()
    FACET_CACHE.clear()
    data = (await client.get("/api/v1/ut/cited/agreements")).json()
    assert data["served_needs_access"] == 1
    row = next(r for r in data["rows"] if r["id"] == rd.id)
    assert row["name"] == "Agreement Deal"
    assert row["kind"] == "read_only"
    assert row["evidence"] == "budget_list"
    assert row["needs_access_served"] == 1
    # share = the deal's slice of all served needs-access refs (1 covered, 1 total)
    assert row["share"] == pytest.approx(1.0)
    assert row["citing_works"] >= 1
    assert row["faculties"] >= 1
    assert row["groups"] >= 1
    # publisher_id = the top publisher most served by the agreement.
    assert row["publisher_id"] in (P1, P2, None)
    # Ended deals stay out: end the deal and it disappears.
    await db.execute(text("UPDATE read_deals SET end_year = 2020 WHERE id = :id"), {"id": rd.id})
    await db.commit()
    FACET_CACHE.clear()
    data = (await client.get("/api/v1/ut/cited/agreements")).json()
    assert all(r["id"] != rd.id for r in data["rows"])
    assert data["served_needs_access"] == 0


@requires_db
async def test_agreements_open_access(cited_api, client, db):  # noqa: F811
    """The OA columns count every reference to the row's publisher in the
    selection, served or not: two rows of one publisher show the same
    values, a year under the 30-reference floor stays null, a row without
    a publisher reads zeros and null, and the need switch moves groups
    between needing access and open."""
    from journal_browser.models import ReadDeal, ReadDealRule
    from test_cited_api import _rebuild_rollup
    from test_cited_oa_trend import _add_work, _refs_for_work

    ut = cited_api
    C5 = "W5000000005"
    rd1 = ReadDeal(
        institution_id=ut.id,
        key="oa-deal-1",
        name="OA Deal One",
        kind="read_only",
        evidence="budget_list",
    )
    rd2 = ReadDeal(
        institution_id=ut.id,
        key="oa-deal-2",
        name="OA Deal Two",
        kind="read_only",
        evidence="budget_list",
    )
    rd3 = ReadDeal(
        institution_id=ut.id,
        key="oa-deal-3",
        name="OA Deal Three",
        kind="read_only",
        evidence="budget_list",
    )
    rd4 = ReadDeal(
        institution_id=ut.id,
        key="oa-deal-4",
        name="OA Deal Four",
        kind="read_only",
        evidence="budget_list",
    )
    db.add_all([rd1, rd2, rd3, rd4])
    await db.flush()
    # The projection would hand every fact to one deal, so the tests pin
    # the read_deal_id values directly: rd1 and rd2 each serve one closed
    # P1 reference (two rows, one publisher), rd3 serves the
    # no-publisher C4 reference, and rd4 serves a closed P2 reference so
    # the table gets a P2 row.
    db.add(ReadDealRule(read_deal_id=rd1.id, rule_type="issn", value="1111-1111"))
    db.add(ReadDealRule(read_deal_id=rd2.id, rule_type="issn", value="1111-1111"))
    # A second closed P1 reference in 2021 and one in 2022, so both deals
    # serve something; w6 carries the bronze C5 reference.
    await _add_work(db, ut, "w4", 2021)
    await _add_work(db, ut, "w5", 2022)
    await _add_work(db, ut, "w6", 2022)
    db.add(_cited("W5oa000001", publication_year=2015))
    db.add(_cited("W5oa000002", publication_year=2016))
    db.add(_cited(C5, publication_year=2017))
    await db.flush()
    db.add_all(
        [
            _fact(
                ut.id,
                "w4",
                "W5oa000001",
                2021,
                2015,
                oa_status="closed",
                top_publisher_id=P1,
                journal_issn_l="1111-1111",
            ),
            _fact(
                ut.id,
                "w5",
                "W5oa000002",
                2022,
                2016,
                oa_status="closed",
                top_publisher_id=P1,
                journal_issn_l="1111-1111",
            ),
            # Bronze needs access under the default switch; a closed P2
            # publisher keeps it out of the open count until the switch
            # moves bronze out of `need`.
            _fact(ut.id, "w6", C5, 2022, 2017, oa_status="bronze", top_publisher_id=P2),
        ]
    )
    await db.flush()
    # 30 closed P1 references in 2022 lift that year over the floor.
    await _refs_for_work(db, ut, "woa", 2022, 30, oa_status="closed", top_publisher_id=P1)
    await db.execute(
        text(
            "UPDATE cited_reference_facts SET read_deal_id = :rd WHERE ctid IN ("
            "SELECT ctid FROM cited_reference_facts WHERE oa_status = 'closed' "
            "AND top_publisher_id = :p1 AND read_deal_id IS NULL "
            "AND citing_year = 2021 LIMIT 1)"
        ),
        {"rd": rd1.id, "p1": P1},
    )
    await db.execute(
        text(
            "UPDATE cited_reference_facts SET read_deal_id = :rd WHERE ctid IN ("
            "SELECT ctid FROM cited_reference_facts WHERE oa_status = 'closed' "
            "AND top_publisher_id = :p1 AND read_deal_id IS NULL LIMIT 1)"
        ),
        {"rd": rd2.id, "p1": P1},
    )
    await db.execute(
        text(
            "UPDATE cited_reference_facts SET read_deal_id = :rd WHERE ctid IN ("
            "SELECT ctid FROM cited_reference_facts WHERE top_publisher_id IS NULL "
            "AND read_deal_id IS NULL LIMIT 1)"
        ),
        {"rd": rd3.id},
    )
    await db.execute(
        text(
            "UPDATE cited_reference_facts SET read_deal_id = :rd WHERE ctid IN ("
            "SELECT ctid FROM cited_reference_facts WHERE oa_status = 'closed' "
            "AND top_publisher_id = :p2 AND read_deal_id IS NULL LIMIT 1)"
        ),
        {"rd": rd4.id, "p2": P2},
    )
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    data = (await client.get("/api/v1/ut/cited/agreements")).json()
    rows = {r["id"]: r for r in data["rows"]}
    # P1 in the selection: 3 scenario refs (2 gold, 1 green) + 2 closed +
    # 30 closed = 35, of which 3 are open.
    for rid in (rd1.id, rd2.id):
        row = rows[rid]
        assert row["publisher_id"] == P1
        assert row["publisher_references"] == 35
        assert row["open_references"] == 3
        assert row["open_share"] == pytest.approx(3 / 35)
        # 2021 holds 2 references (1 open), under the floor; 2022 holds
        # 33 references (2 open: the gold C1 and the green C3).
        assert row["open_trend"]["years"] == [2021, 2022]
        assert row["open_trend"]["values"][0] is None
        assert row["open_trend"]["values"][1] == pytest.approx(2 / 33)
    # Both rows of the one publisher agree.
    assert rows[rd1.id]["open_references"] == rows[rd2.id]["open_references"]
    # P2: two closed C2 references and one bronze C5. The default switch
    # counts only `closed` as needing access, so the bronze reference is
    # open.
    p2 = next(r for r in data["rows"] if r["publisher_id"] == P2)
    assert p2["publisher_references"] == 3
    assert p2["open_references"] == 1
    assert p2["open_share"] == pytest.approx(1 / 3)
    # The no-publisher row reads zeros and null.
    none_row = rows[rd3.id]
    assert none_row["publisher_id"] is None
    assert none_row["publisher_references"] == 0
    assert none_row["open_references"] == 0
    assert none_row["open_share"] is None
    assert none_row["open_trend"] is None

    # Pulling bronze and green into the need switch closes them: only the
    # two gold C1 references stay open for P1, and P2 has none.
    FACET_CACHE.clear()
    data = (await client.get("/api/v1/ut/cited/agreements?need=closed|bronze|green")).json()
    p2 = next(r for r in data["rows"] if r["publisher_id"] == P2)
    assert p2["open_references"] == 0
    p1 = next(r for r in data["rows"] if r["publisher_id"] == P1)
    assert p1["open_references"] == 2

    # The CSV carries the new columns.
    csv = (await client.get("/api/v1/ut/cited/agreements.csv")).text
    header = csv.splitlines()[0]
    for name in ("publisher_references", "open_references", "open_share", "open_trend"):
        assert name in header


@requires_db
async def test_unit_profile_shape_and_mix(cited_api, client, db):  # noqa: F811
    """unit-profile: per-year rows, top journals with relative share,
    two mix periods and a change value, similarity starting at 1."""
    FACET_CACHE.clear()
    resp = await client.get("/api/v1/ut/cited/unit-profile?level=faculty&unit=Science")
    assert resp.status_code == 200
    data = resp.json()
    assert data["level"] == "faculty"
    assert data["unit"] == "Science"
    years = [y["year"] for y in data["years"]]
    assert years == [2021]  # the Science works (w1, w3) cite only in 2021
    for y in data["years"]:
        assert y["citing_works"] > 0
        assert y["references"] > 0
        assert 0.0 <= y["needs_access_share"] <= 1.0
        assert set(y["oa"]) == {"gold", "hybrid", "diamond", "bronze", "green", "closed", "unknown"}
    # Read coverage is a share of the references that need access, so it
    # matches the summary's covered / needs access for the same selection.
    summary = (await client.get("/api/v1/ut/cited?level=faculty&units=Science&cy=2021")).json()
    needs = sum(k["needs_access"] for k in summary["access"])
    covered = sum(k["read_covered"] for k in summary["access"])
    assert needs > 0
    assert data["years"][0]["read_covered_share"] == pytest.approx(covered / needs)
    # Top journals reference the fixture's S1 (Journal A) via w1 (Science).
    top_ids = {r["source_id"] for r in data["top_journals"]}
    assert S1 in top_ids
    assert data["mix_periods"]["a_from"] <= data["mix_periods"]["a_to"]
    assert data["mix_periods"]["b_from"] >= data["mix_periods"]["a_to"]
    assert data["mix"] and {"source_id", "share_a", "share_b", "change"} <= set(
        data["mix"][0].keys()
    )
    # References without a source never enter the mix or the top journals.
    assert all(r["source_id"] != "none" for r in data["mix"] + data["top_journals"])
    assert data["mix_similarity"][0]["similarity"] == pytest.approx(1.0)
    # Unknown unit -> 404.
    resp = await client.get("/api/v1/ut/cited/unit-profile?level=faculty&unit=Nope")
    assert resp.status_code == 404
    # Explicit periods override the halves.
    resp = await client.get(
        "/api/v1/ut/cited/unit-profile?level=faculty&unit=Science&pa=2020-2020&pb=2021-2021"
    )
    periods = resp.json()["mix_periods"]
    # Periods clamp to the years actually present (2021 is the only one).
    assert (periods["a_from"], periods["a_to"]) == (2021, 2021)
    assert (periods["b_from"], periods["b_to"]) == (2021, 2021)


@requires_db
async def test_publisher_read_agreements(cited_api, client, db):  # noqa: F811
    """CitedPublisherRow.read_agreements lists the read agreements serving
    any reference of that publisher in the unfiltered clean set."""

    from journal_browser.models import ReadDeal, ReadDealRule

    ut = cited_api
    rd = ReadDeal(
        institution_id=ut.id,
        key="pub-rd",
        name="Pub Read Deal",
        kind="read_only",
        evidence="budget_list",
    )
    db.add(rd)
    await db.flush()
    db.add(ReadDealRule(read_deal_id=rd.id, rule_type="issn", value="1111-1111"))
    # One closed fact on publisher P1 marked as served by the agreement.
    db.add(_cited("W9000000000", source_id="S1111111111"))
    await db.flush()
    db.add(
        _fact(
            ut.id,
            "w1",
            "W9000000000",
            2021,
            2015,
            top_publisher_id=P1,
            oa_status="closed",
            read_deal_id=rd.id,
        )
    )
    await db.commit()
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    FACET_CACHE.clear()
    data = (await client.get("/api/v1/ut/cited/publishers")).json()
    p1 = next(r for r in data["rows"] if r["publisher_id"] == P1)
    assert p1["read_agreements"] == [{"id": rd.id, "name": "Pub Read Deal"}]
    p2 = next((r for r in data["rows"] if r["publisher_id"] == P2), None)
    if p2 is not None:
        assert p2["read_agreements"] == []
    # Agreements rows carry publisher_id of their biggest served publisher.
    ag = (await client.get("/api/v1/ut/cited/agreements")).json()
    row = next(r for r in ag["rows"] if r["id"] == rd.id)
    assert row["publisher_id"] == P1
