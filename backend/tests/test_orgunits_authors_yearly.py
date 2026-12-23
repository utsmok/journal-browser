"""Year-lens parity for the two yearly caches: the orgunit per-year walk
(`_yearly_unit_walk` + `_slice_walk_counts`) and the author roster
snapshot (`_author_yearly_snapshot` + `_search_authors_from_snapshot`)
must reproduce the per-range SQL numbers exactly for every publication-
year slice — single year, multi-year, window-covering, clamped-partial
and out-of-window — across all three orgunit levels (cross-year author
dedup via the bitmask, shared works counted once, snapshot APC rollups)
and the authors page's filters, sorts and facets (compared dict-for-dict
against the `_search_authors` SQL path)."""

import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.models import (
    ApcEvidence,
    Author,
    AuthorWork,
    HarvestRun,
    Institution,
    JournalFlags,
    Work,
)
from journal_browser.services import authors as authors_service
from journal_browser.services import orgunits as orgunits_service

TNW = "Faculty of Science and Technology"
BMS = "Faculty of Behavioural, Management and Social Sciences"
J1 = "1111-1111"  # deal-covered
J2 = "2222-2222"

#: (level, unit) -> (n_authors, n_works, deal_works) per range. Ann and
#: Ben share w-1 (2021) and w-3 (2023); each publishes in several years,
#: so every slice re-tests the bitmask dedup.
ZERO = {
    "faculty": {TNW: (0, 0, 0), BMS: (0, 0, 0)},
    "group": {"Quantum Matter": (0, 0, 0), "Policy Lab": (0, 0, 0)},
    "institute": {"MESA+ Institute": (0, 0, 0), "TechMed Centre": (0, 0, 0)},
}
FULL = {
    "faculty": {TNW: (2, 5, 2), BMS: (1, 1, 0)},
    "group": {"Quantum Matter": (2, 5, 2), "Policy Lab": (1, 1, 0)},
    "institute": {"MESA+ Institute": (1, 4, 2), "TechMed Centre": (2, 2, 0)},
}
YEARLY_COLUMNS = {
    None: FULL,
    (2018, 2027): FULL,  # outside-window bounds clamp onto the walk
    (2021, 2021): {
        "faculty": {TNW: (2, 1, 1), BMS: (0, 0, 0)},
        "group": {"Quantum Matter": (2, 1, 1), "Policy Lab": (0, 0, 0)},
        "institute": {"MESA+ Institute": (1, 1, 1), "TechMed Centre": (0, 0, 0)},
    },
    (2022, 2023): {
        "faculty": {TNW: (2, 3, 1), BMS: (0, 0, 0)},
        "group": {"Quantum Matter": (2, 3, 1), "Policy Lab": (0, 0, 0)},
        "institute": {"MESA+ Institute": (1, 2, 1), "TechMed Centre": (0, 0, 0)},
    },
    (2023, 2023): {
        "faculty": {TNW: (2, 2, 0), BMS: (0, 0, 0)},
        "group": {"Quantum Matter": (2, 2, 0), "Policy Lab": (0, 0, 0)},
        "institute": {"MESA+ Institute": (1, 1, 0), "TechMed Centre": (0, 0, 0)},
    },
    (2024, 2026): {
        "faculty": {TNW: (1, 1, 0), BMS: (0, 0, 0)},
        "group": {"Quantum Matter": (1, 1, 0), "Policy Lab": (0, 0, 0)},
        "institute": {"MESA+ Institute": (1, 1, 0), "TechMed Centre": (1, 1, 0)},
    },
    (2020, 2020): {
        "faculty": {TNW: (0, 0, 0), BMS: (1, 1, 0)},
        "group": {"Quantum Matter": (0, 0, 0), "Policy Lab": (1, 1, 0)},
        "institute": {"MESA+ Institute": (0, 0, 0), "TechMed Centre": (1, 1, 0)},
    },
    (2019, 2019): ZERO,  # entirely outside the walk: every unit at zero
}

#: Full-window APC rollups (latest period per doi); attribute columns,
#: so they stay identical in every slice.
APC_ROLLUPS = {
    "faculty": {TNW: (650.0, 4), BMS: (999.0, 1)},
    "group": {"Quantum Matter": (650.0, 4), "Policy Lab": (999.0, 1)},
    "institute": {"MESA+ Institute": (600.0, 3), "TechMed Centre": (999.0, 1)},
}


@pytest.fixture
async def yearly_api(db, institution_factory):
    """ut (window 2020-2026): Ann (TNW / Quantum Matter / MESA+, orcid)
    and Ben (TNW / Quantum Matter) share the 2021 deal work w-1 and the
    2023 work w-3; Ann also has 2022 + 2025 works. Dee (BMS / Policy Lab
    / TechMed) holds the 2020 work, Hal (TechMed only) the 2026 one, Fay
    (Policy Lab) counts 60 denormalized works but has no stored edges,
    and unconfirmed Gus never aggregates. J1 is deal-covered; the latest
    APC evidence period per doi wins (2022 beats 2021 on 10.1/a)."""
    ut = await institution_factory(code="ut", data_window_start=2020, data_window_end=2026)
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    db.add_all([journal_factory(J1, publisher_name="Springer"), journal_factory(J2)])
    db.add_all(
        [
            JournalFlags(institution_id=ut.id, issn_l=J1, works_window_plus=10, deal_covered=True),
            JournalFlags(institution_id=ut.id, issn_l=J2, works_window_plus=10),
        ]
    )

    def _author(uuid, name, *, n_works=0, last_pub=None, **kw):
        return Author(
            institution_id=ut.id,
            pure_uuid=uuid,
            name=name,
            n_works=n_works,
            last_pub_year=last_pub,
            confirmed=kw.pop("confirmed", True),
            **kw,
        )

    db.add_all(
        [
            _author(
                "a-ann",
                "Ann Alpha",
                faculty=TNW,
                research_group="Quantum Matter",
                institute="MESA+ Institute",
                n_works=40,
                last_pub=2024,
                primary_topic="Physics",
                orcid="0000-0002-1111-1111",
            ),
            _author(
                "a-ben",
                "Ben Beta",
                faculty=TNW,
                research_group="Quantum Matter",
                n_works=5,
                last_pub=2023,
                primary_topic="Chemistry",
            ),
            _author(
                "a-cee", "Cee Cee", faculty=TNW, n_works=1, last_pub=2021, primary_topic="Physics"
            ),
            _author(
                "a-dee",
                "Dee Delta",
                faculty=BMS,
                research_group="Policy Lab",
                institute="TechMed Centre",
                n_works=1,
                last_pub=2020,
                primary_topic="Governance",
            ),
            _author(
                "a-fay",
                "Fay Fifty",
                faculty=BMS,
                research_group="Policy Lab",
                n_works=60,
                primary_topic="Governance",
            ),
            _author(
                "a-gus",
                "Gus Hidden",
                faculty=TNW,
                research_group="Secret Group",
                n_works=100,
                last_pub=2025,
                confirmed=False,
                primary_topic="Physics",
            ),
            _author(
                "a-hal",
                "Hal Institute",
                institute="TechMed Centre",
                n_works=3,
                last_pub=2026,
                primary_topic="Imaging",
            ),
        ]
    )

    def _work(uuid, year, issn, doi):
        return Work(
            institution_id=ut.id,
            pure_uuid=uuid,
            title=f"Work {uuid}",
            norm_title=f"work {uuid}",
            year=year,
            journal_issn_l=issn,
            doi_normalized=doi,
            first_seen_run=run.id,
            last_seen_run=run.id,
        )

    db.add_all(
        [
            _work("w-1", 2021, J1, "10.1/a"),
            _work("w-2", 2022, J1, "10.1/b"),
            _work("w-3", 2023, J2, None),
            _work("w-4", 2023, J2, "10.1/d"),
            _work("w-5", 2025, J2, "10.1/e"),
            _work("w-6", 2020, J2, "10.1/f"),
            _work("w-7", 2026, J2, None),
        ]
    )
    await db.flush()  # works must exist before the author edges
    db.add_all(
        [
            AuthorWork(institution_id=ut.id, author_pure_uuid="a-ann", work_pure_uuid="w-1"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a-ben", work_pure_uuid="w-1"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a-ann", work_pure_uuid="w-2"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a-ann", work_pure_uuid="w-3"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a-ben", work_pure_uuid="w-3"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a-ben", work_pure_uuid="w-4"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a-ann", work_pure_uuid="w-5"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a-dee", work_pure_uuid="w-6"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a-hal", work_pure_uuid="w-7"),
            ApcEvidence(institution_id=ut.id, doi="10.1/a", period=2021, euro=150),
            ApcEvidence(institution_id=ut.id, doi="10.1/a", period=2022, euro=100),
            ApcEvidence(institution_id=ut.id, doi="10.1/b", period=2023, euro=200),
            ApcEvidence(institution_id=ut.id, doi="10.1/d", period=2022, euro=50),
            ApcEvidence(institution_id=ut.id, doi="10.1/e", period=2024, euro=300),
            ApcEvidence(institution_id=ut.id, doi="10.1/f", period=2019, euro=999),
        ]
    )
    await db.commit()
    return ut


async def _inst(db, iid: int) -> Institution:
    return (await db.scalars(select(Institution).where(Institution.id == iid))).one()


def _by_name(items: list[dict], name: str) -> dict:
    return next(item for item in items if item["name"] == name)


@requires_db
async def test_orgunit_yearly_columns_across_ranges(db, yearly_api):
    ut = yearly_api
    inst = await _inst(db, ut.id)
    for year_range, expected in YEARLY_COLUMNS.items():
        for level, units in expected.items():
            body = await orgunits_service.search_orgunits(
                db, institution=inst, level=level, sort="name", year_range=year_range
            )
            # Units without in-range works stay listed at zero.
            assert body["total"] == len(units), (year_range, level)
            for name, (n_authors, n_works, deal_works) in units.items():
                item = _by_name(body["items"], name)
                assert (item["n_authors"], item["n_works"], item["deal_works"]) == (
                    n_authors,
                    n_works,
                    deal_works,
                ), (year_range, level, name)
                apc_total, apc_n = APC_ROLLUPS[level][name]
                assert item["apc_euro_total"] == apc_total, (year_range, level, name)
                assert item["apc_n"] == apc_n, (year_range, level, name)


@requires_db
async def test_orgunit_facets_and_sorts_with_range(db, yearly_api):
    ut = yearly_api
    inst = await _inst(db, ut.id)
    rng = (2022, 2023)

    # Default works sort: Quantum Matter (3) ahead of Policy Lab (0).
    body = await orgunits_service.search_orgunits(
        db, institution=inst, level="group", year_range=rng
    )
    assert [i["name"] for i in body["items"]] == ["Quantum Matter", "Policy Lab"]
    assert body["facets"] == {
        "faculty": {BMS: 1, TNW: 1},
        "size": {"1-4": 1, "5-19": 0, "20-49": 0, "50+": 0},
        "uses_deals": {"yes": 1, "no": 1},
    }

    # The 2020 slice flips the works order: only Policy Lab has a work.
    body = await orgunits_service.search_orgunits(
        db, institution=inst, level="group", year_range=(2020, 2020)
    )
    assert [i["name"] for i in body["items"]] == ["Policy Lab", "Quantum Matter"]

    for sort, expected in [
        ("name", ["Policy Lab", "Quantum Matter"]),
        ("authors", ["Quantum Matter", "Policy Lab"]),
        ("deal_works", ["Quantum Matter", "Policy Lab"]),
    ]:
        body = await orgunits_service.search_orgunits(
            db, institution=inst, level="group", sort=sort, year_range=rng
        )
        assert [i["name"] for i in body["items"]] == expected, sort

    # The works strata filter evaluates the sliced columns (own facet
    # dimension keeps counting all units).
    body = await orgunits_service.search_orgunits(
        db, institution=inst, level="group", works=["1-4"], year_range=rng
    )
    assert [i["name"] for i in body["items"]] == ["Quantum Matter"]
    assert body["facets"]["size"] == {"1-4": 1, "5-19": 0, "20-49": 0, "50+": 0}
    assert body["facets"]["faculty"] == {TNW: 1}
    assert body["facets"]["uses_deals"] == {"yes": 1, "no": 0}


@requires_db
async def test_orgunit_walk_slices_clamp_and_empty(db, yearly_api, institution_factory):
    ut = yearly_api
    inst = await _inst(db, ut.id)
    walk = await orgunits_service._yearly_unit_walk(db, inst)
    assert (walk.base_year, walk.max_year) == (2020, 2026)
    full = orgunits_service._slice_walk_counts(walk, None)
    assert full["faculty"][TNW] == (2, 5, 2)
    # Partial overlap clamps both bounds onto the walk window.
    assert orgunits_service._slice_walk_counts(walk, (2018, 2021)) == {
        "faculty": {TNW: (2, 1, 1), BMS: (1, 1, 0)},
        "group": {"Quantum Matter": (2, 1, 1), "Policy Lab": (1, 1, 0)},
        "institute": {"MESA+ Institute": (1, 1, 1), "TechMed Centre": (1, 1, 0)},
    }
    assert orgunits_service._slice_walk_counts(walk, (2018, 2027)) == full
    # No overlap: empty dicts per level, callers default the units to zero.
    assert orgunits_service._slice_walk_counts(walk, (2000, 2010)) == {
        lv: {} for lv in ("faculty", "group", "institute")
    }

    empty = await institution_factory(code="empty")
    empty_inst = await _inst(db, empty.id)
    empty_walk = await orgunits_service._yearly_unit_walk(db, empty_inst)
    assert (empty_walk.base_year, empty_walk.max_year) == (0, -1)
    assert all(not levels for levels in empty_walk.by_year.values())
    body = await orgunits_service.search_orgunits(
        db, institution=empty_inst, level="faculty", year_range=(2021, 2021)
    )
    assert body["items"] == [] and body["total"] == 0


@requires_db
async def test_author_snapshot_matches_sql_across_ranges(db, yearly_api):
    ut = yearly_api
    (await db.get(Author, (ut.id, "a-dee"))).last_pub_year = 2018
    await db.commit()
    ranges = [None, (2021, 2022), (2023, 2026), (2020, 2020), (2018, 2027)]
    cases: list[dict] = [
        {},
        {"sort": "name_asc"},
        {"sort": "name_desc"},
        {"sort": "last_pub_desc"},
        {"works": ["1-4"]},
        {"works": ["50+"]},
        {"last_pub": ["none"]},
        {"last_pub": ["2022-2024"]},
        {"last_pub": ["before-2020"]},
        {"faculty": [TNW]},
        {"org": ["Quantum Matter"]},
        {"topic": ["Physics"]},
        {"has_orcid": "yes"},
        {"has_orcid": "no"},
        {"has_orcid": "garbage"},
        {"faculty": [TNW], "works": ["1-4"], "sort": "last_pub_desc"},
        {"offset": 1, "limit": 1},
    ]
    for year_range in ranges:
        for case in cases:
            limit = case.get("limit", 25)
            filters = {k: v for k, v in case.items() if k != "limit"}
            served = await authors_service.search_authors(
                db, ut.id, None, limit, True, year_range=year_range, **filters
            )
            sql = await authors_service._search_authors(
                db, ut.id, None, limit, True, year_range=year_range, **filters
            )
            assert served == sql, (year_range, case)

    old = await authors_service.search_authors(db, ut.id, None, 25, True, last_pub=["before-2020"])
    assert [a["pure_uuid"] for a in old["items"]] == ["a-dee"]
    assert {"value": "before-2020", "count": 1} in old["facets"]["last_pub"]

    # Spot-check the slicing itself (50+ is the denormalized snapshot only).
    scoped = await authors_service.search_authors(
        db, ut.id, None, 25, True, year_range=(2021, 2022)
    )
    assert scoped["total"] == 6
    ann = _by_name(scoped["items"], "Ann Alpha")
    assert (ann["n_works"], ann["last_pub_year"]) == (2, 2022)
    fay = _by_name(scoped["items"], "Fay Fifty")
    assert (fay["n_works"], fay["last_pub_year"]) == (0, None)
    unscoped = await authors_service.search_authors(db, ut.id, None, 25, True)
    assert (_by_name(unscoped["items"], "Fay Fifty")["n_works"]) == 60
    # A q search still rides the SQL path, with or without a range.
    q_hit = await authors_service.search_authors(db, ut.id, "Alpha", 25, True)
    assert q_hit["total"] == 1 and q_hit["q_match"] == "name"
    q_ranged = await authors_service.search_authors(
        db, ut.id, "Alpha", 25, True, year_range=(2021, 2022)
    )
    assert q_ranged["total"] == 1


@requires_db
async def test_author_snapshot_empty_institution(db, yearly_api, institution_factory):
    ut = yearly_api
    empty = await institution_factory(code="no-authors")
    empty_inst = await _inst(db, empty.id)
    served = await authors_service.search_authors(db, empty_inst.id, None, 25, True)
    sql = await authors_service._search_authors(db, empty_inst.id, None, 25, True)
    assert (
        served
        == sql
        == {"enabled": False, "total": 0, "items": [], "facets": {}, "q_match": "name"}
    )
    # A ranged call over a real roster never leaks into the empty one.
    scoped = await authors_service.search_authors(
        db, ut.id, None, 25, True, year_range=(2023, 2026)
    )
    assert scoped["enabled"] is True and scoped["total"] == 6


@requires_db
async def test_orgunits_empty_page_topics_skips_unfiltered_scan(db, yearly_api):
    ut = await _inst(db, yearly_api.id)
    assert await orgunits_service._unit_topics(db, ut.id, "faculty", True, [], 3) == {}
    empty_page = await orgunits_service.search_orgunits(
        db,
        institution=ut,
        level="faculty",
        offset=10_000,
        limit=25,
        include_facets=True,
        year_range=(2021, 2022),
    )
    assert empty_page["items"] == []
