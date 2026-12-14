"""Year-range fast paths: with default filters and any custom publication
year range, the collaboration endpoints slice a cached per-year snapshot
and the cited summary slices a cached per-year index. Every fast response
is compared against the direct SQL path for the same request, and the
cited distinct counts are checked against known dedup cases (a cited
work, author or publisher cited in several years counts once)."""

import importlib
import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from conftest import journal_factory, requires_db
from journal_browser.harvest.cited_works import _PROJECT_ROLLUP_SQL
from journal_browser.models import (
    Author,
    AuthorWork,
    CitedReferenceFact,
    CitedWork,
    CitedWorkUnit,
    Deal,
    DealInstitution,
    DealJournal,
    FunderAlias,
    HarvestRun,
    OpenaireWorkFacts,
    OpenalexPublisher,
    PartnerInstitution,
    Publisher,
    ReadDeal,
    Work,
    WorkFunder,
    WorkPartner,
    WorkPureAuthor,
)
from journal_browser.services import cache, collaborations
from journal_browser.services.cited.filters import CitedFilters
from journal_browser.services.cited.summary import summary as cited_summary
from journal_browser.services.collaborations import CollaborationFilters

P1, P2, P3 = "01a2b3c04", "02b3c4d05", "03c4d5e06"
PUB1, PUB2, PUB9 = "P1111111111", "P2222222222", "P9999999999"
C1, C2, C3, C4, C5 = (
    "W1000000000",
    "W2000000000",
    "W3000000000",
    "W4000000000",
    "W5000000000",
)
S1, S2, S3 = "S1111111111", "S2222222222", "S3333333333"
ISSN_A, ISSN_B = "1111-1111", "2222-2222"

# (work, partner, payload that supplied the link, corresponding author,
# author positions held at the partner)
LINKS = (
    ("w1", P1, "openalex", True, 2),
    ("w1", P2, "openaire", False, 1),
    ("w2", P1, "openalex", False, 1),
    ("w3", P3, "openaire", False, 3),
    ("w4", P1, "openalex", False, 1),
    ("w7", P1, "openalex", False, 1),
    ("w8", P1, "openalex", False, 1),
)


def _clear_caches() -> None:
    cache.FACET_CACHE.clear()
    cache.SNAPSHOT_CACHE.clear()


async def _collab_parity(db, ut, monkeypatch, filters, **kw):
    """The fast-path response and the direct-SQL response for the same
    request, both rebuilt with cold caches; equal or the test fails."""
    _clear_caches()
    fast = await collaborations.search_collaborations(db, ut, filters, **kw)
    _clear_caches()
    with monkeypatch.context() as m:
        m.setattr(collaborations, "_is_default_collab_filters", lambda f: False)
        slow = await collaborations.search_collaborations(db, ut, filters, **kw)
    assert fast == slow
    return fast


async def _map_parity(db, ut, monkeypatch, filters) -> str:
    _clear_caches()
    fast = bytes((await collaborations.collaboration_map(db, ut, filters)).body).decode()
    _clear_caches()
    with monkeypatch.context() as m:
        m.setattr(collaborations, "_is_default_collab_filters", lambda f: False)
        slow = bytes((await collaborations.collaboration_map(db, ut, filters)).body).decode()
    assert fast == slow
    return fast


async def _cited_parity(db, ut, monkeypatch, filters, unit="references"):
    summary_mod = importlib.import_module("journal_browser.services.cited.summary")
    _clear_caches()
    fast = await cited_summary(db, ut, filters, unit)
    _clear_caches()
    with monkeypatch.context() as m:
        m.setattr(summary_mod, "_is_default_cited_summary", lambda f, u: False)
        slow = await cited_summary(db, ut, filters, unit)
    assert fast == slow
    return fast


@pytest.fixture
async def collab_yearly(db, institution_factory):
    """ut (window 2020 onward) with works w1..w6 in 2020..2025 (w7 retired,
    w8 a dataset), author a1 (ET) on w1..w3 and a2 (EWI) on w4, partner
    links as in LINKS, funders F1/F2 and OpenAIRE projects p1/p2. The same
    scenario as the collaborations API tests."""
    ut = await institution_factory(code="ut", data_window_start=2020)
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add_all(
        [
            run,
            journal_factory(
                ISSN_A, openalex_id="J-A", title="Journal A", topics=[{"display_name": "Physics"}]
            ),
            journal_factory(
                ISSN_B, openalex_id="J-B", title="Journal B", topics=[{"display_name": "Chemistry"}]
            ),
        ]
    )
    await db.flush()

    def work(n: int, work_type: str = "info:eu-repo/semantics/article") -> Work:
        return Work(
            institution_id=ut.id,
            pure_uuid=f"w{n}",
            title=f"Work {n}",
            norm_title=f"work {n}",
            year=2019 + n,
            doi_normalized=f"10.0/w{n}",
            work_type=work_type,
            oa_status=("gold", "hybrid", "green", "closed", "bronze", "diamond")[(n - 1) % 6],
            journal_issn_l=(ISSN_A, ISSN_B)[(n - 1) % 2],
            first_seen_run=run.id,
            last_seen_run=run.id,
        )

    retired = work(7)
    retired.retired_at = datetime(2025, 1, 1, tzinfo=UTC)
    db.add_all([*(work(n) for n in range(1, 7)), work(8, "dataset"), retired])
    db.add_all(
        [
            Author(
                institution_id=ut.id,
                pure_uuid="a1",
                name="Test Author",
                faculty="ET",
                confirmed=True,
            ),
            Author(
                institution_id=ut.id,
                pure_uuid="a2",
                name="Second Author",
                faculty="EWI",
                confirmed=True,
            ),
        ]
    )
    await db.flush()
    db.add_all(
        AuthorWork(institution_id=ut.id, author_pure_uuid=author, work_pure_uuid=w)
        for author, works in (("a1", ("w1", "w2", "w3")), ("a2", ("w4",)))
        for w in works
    )
    db.add_all(
        WorkPureAuthor(
            institution_id=ut.id,
            work_pure_uuid=w,
            person_uuid="a1",
            position=1,
            first_names="Test",
            family_names="Author",
        )
        for w in ("w1", "w2", "w3")
    )
    db.add_all(
        [
            WorkFunder(
                institution_id=ut.id,
                pure_uuid="w1",
                funder_openalex_id="F1",
                funder_name="Alpha Foundation",
                award="A1",
            ),
            WorkFunder(
                institution_id=ut.id,
                pure_uuid="w2",
                funder_openalex_id="F1",
                funder_name="Alpha Foundation",
            ),
            WorkFunder(
                institution_id=ut.id,
                pure_uuid="w4",
                funder_openalex_id="F2",
                funder_name="Beta Fund",
            ),
            WorkFunder(
                institution_id=ut.id,
                pure_uuid="w3",
                funder_openalex_id="F2",
                funder_name="Beta Fund",
                award="B1",
            ),
        ]
    )
    db.add_all(
        [
            OpenaireWorkFacts(
                institution_id=ut.id,
                pure_uuid="w1",
                source_pk="oai:w1",
                projects=[
                    {
                        "id": "p1",
                        "funder": "European Commission",
                        "code": "812345",
                        "acronym": "PROJ",
                    }
                ],
            ),
            OpenaireWorkFacts(
                institution_id=ut.id,
                pure_uuid="w4",
                source_pk="oai:w4",
                projects=[{"id": "p2", "funder": "NWO"}],
            ),
            FunderAlias(funder_name="NWO", funder_openalex_id="F2", rule="grant", works=3),
        ]
    )
    db.add_all(
        [
            PartnerInstitution(
                ror=P1,
                name="Alpha University",
                org_type="education",
                country_code="NL",
                city="Enschede",
                lat=52.2,
                lng=6.9,
                status="active",
                openalex_id="I1",
                search_text="alpha university | enschede | au | 01a2b3c04",
                acronyms=["au"],
            ),
            PartnerInstitution(
                ror=P2,
                name="Beta Institute",
                org_type="nonprofit",
                country_code="DE",
                search_text="beta institute | 02b3c4d05",
            ),
            PartnerInstitution(
                ror=P3,
                name="Alpha College",
                org_type="education",
                country_code="US",
                lat=41.0,
                lng=-74.0,
                search_text="alpha college | 03c4d5e06",
            ),
        ]
    )
    await db.flush()
    db.add_all(
        WorkPartner(
            institution_id=ut.id,
            work_pure_uuid=w,
            partner_ror=ror,
            source=source,
            corresponding=corresponding,
            authorships=authorships,
        )
        for w, ror, source, corresponding, authorships in LINKS
    )
    await db.commit()
    return ut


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


def _fact(institution_id, pure, cited_w, citing_year, pub_year=None, *, own=False, **kw):
    return CitedReferenceFact(
        institution_id=institution_id,
        pure_uuid=pure,
        cited_w_id=cited_w,
        citing_year=citing_year,
        age_years=citing_year - pub_year if pub_year else None,
        cited_is_own=own,
        publication_year=pub_year,
        is_retracted=False,
        is_paratext=False,
        citing_work_type="article",
        **kw,
    )


async def _rebuild_rollup(db, iid: int) -> None:
    await db.execute(
        text("DELETE FROM cited_reference_rollup WHERE institution_id = :iid"), {"iid": iid}
    )
    await db.execute(_PROJECT_ROLLUP_SQL, {"iid": iid})


@pytest.fixture
async def cited_yearly(db, institution_factory):
    """ut with references in citing years 2021..2024. C1 is cited in 2021,
    2022 and 2024 (by three different citing works), C5 in 2023 and 2024:
    the cited-side distinct counts must deduplicate across years. C5's
    source S3 has no journals row, so its facet label falls back to the
    cited work's source_name."""
    ut = await institution_factory(
        code="ut", data_window_start=2020, require_confirmed_affiliation=True
    )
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

    db.add_all(
        [work("w1", 2021), work("w2", 2022), work("w3", 2021), work("w4", 2023), work("w5", 2024)]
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
                institution_id=ut.id,
                pure_uuid="a2",
                name="A Two",
                faculty="Health",
                confirmed=True,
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
            AuthorWork(institution_id=ut.id, author_pure_uuid="a1", work_pure_uuid="w4"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a2", work_pure_uuid="w2"),
            AuthorWork(institution_id=ut.id, author_pure_uuid="a3", work_pure_uuid="w3"),
        ]
    )
    db.add_all(
        [
            CitedWorkUnit(institution_id=ut.id, pure_uuid="w1", level="faculty", unit="Science"),
            CitedWorkUnit(institution_id=ut.id, pure_uuid="w2", level="faculty", unit="Health"),
            CitedWorkUnit(institution_id=ut.id, pure_uuid="w3", level="faculty", unit="Science"),
            CitedWorkUnit(institution_id=ut.id, pure_uuid="w4", level="faculty", unit="Science"),
        ]
    )

    pub_a = Publisher(name="Deal Publisher A")
    db.add(pub_a)
    await db.flush()
    deal = Deal(
        publisher_id=pub_a.id, consortium="UNL", status="current", start_year=2020, end_year=2026
    )
    db.add(deal)
    await db.flush()
    read_deal = ReadDeal(
        institution_id=ut.id,
        key="elsevier-read",
        name="Elsevier Read",
        kind="read_only",
        start_year=2020,
        end_year=2026,
        evidence="manual",
    )
    db.add(read_deal)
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
                openalex_id=PUB1,
                display_name="Alpha Publishers",
                lineage=[PUB1],
                canonical_id=PUB1,
                canonical_name="Alpha Publishers",
            ),
            OpenalexPublisher(
                openalex_id=PUB2,
                display_name="Beta Books",
                lineage=[PUB2],
                canonical_id=PUB2,
                canonical_name="Beta Books",
            ),
            OpenalexPublisher(
                openalex_id=PUB9,
                display_name="Imprint Nine",
                lineage=[PUB9, PUB1],
                canonical_id=PUB1,
                canonical_name="Alpha Publishers",
            ),
        ]
    )
    db.add(journal_factory(ISSN_A, openalex_id=S1, title="Journal A"))
    db.add(journal_factory(ISSN_B, openalex_id=S2, title="Journal B"))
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
                host_org_id=PUB1,
                host_org_name="Alpha Publishers",
                top_publisher_id=PUB1,
                top_publisher_name="Alpha Publishers",
                is_oa=True,
                oa_status="gold",
                best_oa_license="cc-by",
                primary_license="cc-by",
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
                top_publisher_id=PUB2,
                top_publisher_name="Beta Books",
                oa_status="closed",
            ),
            _cited(
                C3,
                title="Cited Three",
                publication_year=2010,
                source_id=S1,
                source_name="Journal A",
                source_issn_l=ISSN_A,
                journal_issn_l=ISSN_A,
                host_org_id=PUB9,
                host_org_name="Imprint Nine",
                top_publisher_id=PUB1,
                top_publisher_name="Alpha Publishers",
                oa_status="green",
                work_type="book",
            ),
            _cited(C4, title="Own Earlier Work", publication_year=None, oa_status="closed"),
            _cited(
                C5,
                title="Cited Five",
                publication_year=2012,
                source_id=S3,
                source_name="Fallback Journal",
                top_publisher_id=PUB1,
                top_publisher_name="Alpha Publishers",
                oa_status="bronze",
                field="Materials",
            ),
        ]
    )
    await db.flush()
    db.add_all(
        [
            # w1 (2021, Science) cites C1 (deal + read deal) and C2;
            # w3 (2021, Science) cites its own C4 (no publisher, no
            # source) and C2; w2 (2022, Health) cites C1 and C3 (book);
            # w4 (2023, Science) cites C5 (source S3, no journals row);
            # w5 (2024, no author, no unit) cites C1 and C5.
            _fact(
                ut.id,
                "w1",
                C1,
                2021,
                2015,
                deal_id=deal.id,
                read_deal_id=read_deal.id,
                top_publisher_id=PUB1,
                host_org_id=PUB1,
                journal_issn_l=ISSN_A,
                source_id=S1,
                source_type="journal",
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
                top_publisher_id=PUB2,
                journal_issn_l=ISSN_B,
                source_id=S2,
                source_type="journal",
                field="Chemistry",
                oa_status="closed",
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
                top_publisher_id=PUB2,
                journal_issn_l=ISSN_B,
                source_id=S2,
                source_type="journal",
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
                read_deal_id=read_deal.id,
                top_publisher_id=PUB1,
                host_org_id=PUB1,
                journal_issn_l=ISSN_A,
                source_id=S1,
                source_type="journal",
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
                top_publisher_id=PUB1,
                host_org_id=PUB9,
                journal_issn_l=ISSN_A,
                source_id=S1,
                source_type="journal",
                field="Physics",
                oa_status="green",
                work_type="book",
                language="en",
            ),
            _fact(
                ut.id,
                "w4",
                C5,
                2023,
                2012,
                top_publisher_id=PUB1,
                source_id=S3,
                source_type="journal",
                field="Materials",
                oa_status="bronze",
                work_type="article",
                language="en",
            ),
            _fact(
                ut.id,
                "w5",
                C1,
                2024,
                2015,
                deal_id=deal.id,
                read_deal_id=read_deal.id,
                top_publisher_id=PUB1,
                host_org_id=PUB1,
                journal_issn_l=ISSN_A,
                source_id=S1,
                source_type="journal",
                field="Physics",
                best_oa_license="cc-by",
                oa_status="gold",
                work_type="article",
                language="en",
            ),
            _fact(
                ut.id,
                "w5",
                C5,
                2024,
                2012,
                top_publisher_id=PUB1,
                source_id=S3,
                source_type="journal",
                field="Materials",
                oa_status="bronze",
                work_type="article",
                language="en",
            ),
        ]
    )
    await db.flush()
    await _rebuild_rollup(db, ut.id)
    await db.commit()
    return ut


@requires_db
async def test_collab_search_matches_sql_across_ranges(db, collab_yearly, monkeypatch):
    """Any year range with default filters gives the exact response the
    direct SQL path gives: items, totals, trend, facets, sorts, paging."""
    ut = collab_yearly
    cases = [
        # (year_range, sort, direction, offset, limit, include_facets)
        (None, "works", "desc", 0, 50, True),
        ((2021, 2023), "works", "desc", 0, 50, True),
        ((2022, 2022), "name", "asc", 0, 50, True),
        ((2026, 2027), "works", "desc", 0, 50, True),
        ((2021, 2023), "oa_share", "asc", 1, 1, False),
        ((2021, 2023), "works", "desc", 0, 50, False),
    ]
    for year_range, sort, direction, offset, limit, include_facets in cases:
        filters = CollaborationFilters(year_range=year_range)
        body = await _collab_parity(
            db,
            ut,
            monkeypatch,
            filters,
            sort=sort,
            direction=direction,
            offset=offset,
            limit=limit,
            include_facets=include_facets,
        )
        rors = [item.ror for item in body.items]
        if year_range == (2021, 2023):
            # w2 and w4 reach P1, w3 reaches P3; P2's only link (w1, 2020)
            # falls outside the range.
            if offset == 0 and sort == "works":
                assert rors == [P1, P3]
            else:
                assert len(rors) == 1
            assert (body.total_works, body.works_with_partner) == (3, 3)
            assert [r.year for r in body.trend] == [2021, 2022, 2023]
            assert body.year_from == 2021 and body.year_to == 2023
        elif year_range == (2022, 2022):
            assert rors == [P3]
        elif year_range == (2026, 2027):
            assert (rors, body.total_partners, body.total_works, body.trend) == ([], 0, 0, [])
        else:
            assert rors == [P1, P3, P2]  # works desc, then name asc
            assert (body.total_works, body.works_with_partner) == (6, 4)


@requires_db
async def test_collab_trend_sums_match_the_year_slice(db, collab_yearly, monkeypatch):
    """The sliced trend rows add up to the sliced totals, per the design
    contract the fast path must keep with the SQL path."""
    ut = collab_yearly
    filters = CollaborationFilters(year_range=(2021, 2023))
    body = await _collab_parity(
        db,
        ut,
        monkeypatch,
        filters,
        sort="works",
        direction="desc",
        offset=0,
        limit=50,
        include_facets=True,
    )
    assert body.total_works == sum(r.total_works for r in body.trend)
    assert body.works_with_partner == sum(r.with_partner for r in body.trend)
    assert body.oa_works == sum(
        getattr(r, f"oa_{status}")
        for r in body.trend
        for status in ("gold", "diamond", "hybrid", "green", "bronze")
    )
    assert body.closed_works == sum(r.oa_closed for r in body.trend)


@requires_db
async def test_collab_map_matches_sql_across_ranges(db, collab_yearly, monkeypatch):
    ut = collab_yearly
    for year_range in (None, (2021, 2023), (2022, 2022), (2026, 2027)):
        body = json.loads(
            await _map_parity(db, ut, monkeypatch, CollaborationFilters(year_range=year_range))
        )
        rors = [row[0] for row in body["items"]]
        if year_range == (2021, 2023):
            # Only partners with coordinates; P2 has none, and its only
            # link falls outside the range anyway.
            assert rors == [P1, P3]
            assert body["unmapped"] == 0
        elif year_range == (2022, 2022):
            assert rors == [P3]
        elif year_range == (2026, 2027):
            assert (rors, body["unmapped"]) == ([], 0)
        else:
            assert rors == [P1, P3]
            assert body["unmapped"] == 1  # P2 has no coordinates


@requires_db
async def test_cited_summary_matches_sql_across_ranges(db, cited_yearly, monkeypatch):
    ut = cited_yearly
    for year_range in ((2021, 2024), (2022, 2023), (2023, 2023), (2030, 2031), (2024, 2022)):
        body = await _cited_parity(db, ut, monkeypatch, CitedFilters(year_range=year_range))
        if year_range == (2021, 2024):
            assert body.totals.count == 9
        elif year_range == (2022, 2023):
            assert body.totals.count == 3
        elif year_range == (2023, 2023):
            assert body.totals.count == 1
        else:
            # Empty (or inverted) range: zeros and empty lists, but the
            # real year range, like the SQL path.
            assert body.totals.count == 0
            assert body.totals.cited_works == 0
            assert body.access == []
            assert all(
                facet == []
                for facet in (
                    body.facets.pub,
                    body.facets.src,
                    body.facets.units,
                    body.facets.oa,
                    body.facets.deal,
                    body.facets.read,
                )
            )
            assert (body.year_range.min, body.year_range.max) == (2021, 2024)


@requires_db
async def test_cited_distinct_counts_deduplicate_across_years(db, cited_yearly, monkeypatch):
    """A cited work (C1: 2021, 2022, 2024), an author (a1: 2021, 2023) and
    a publisher (PUB1: every year) count once over the full range even
    though they appear in several years; per-year slices still split."""
    ut = cited_yearly
    full = await _cited_parity(db, ut, monkeypatch, CitedFilters(year_range=(2021, 2024)))
    t = full.totals
    assert (t.count, t.cited_works, t.publishers, t.citing_authors, t.citing_works) == (
        9,
        5,
        2,
        3,
        5,
    )
    # C1 rides the deal (publish) and the read deal; C2/C4 are closed and
    # uncovered (C1 is gold, so it does not need access).
    assert (
        t.in_deal,
        t.in_read,
        t.needs_access,
        t.needs_access_covered,
        t.needs_access_uncovered,
    ) == (3, 3, 3, 0, 3)
    assert (t.oa.gold, t.oa.green, t.oa.bronze, t.oa.closed) == (3, 1, 2, 3)

    only_2021 = await _cited_parity(db, ut, monkeypatch, CitedFilters(year_range=(2021, 2021)))
    assert (
        only_2021.totals.count,
        only_2021.totals.cited_works,
        only_2021.totals.citing_authors,
        only_2021.totals.citing_works,
    ) == (4, 3, 2, 2)
    only_2023 = await _cited_parity(db, ut, monkeypatch, CitedFilters(year_range=(2023, 2023)))
    assert (
        only_2023.totals.count,
        only_2023.totals.cited_works,
        only_2023.totals.citing_authors,
    ) == (1, 1, 1)


@requires_db
async def test_cited_facets_match_sql_values(db, cited_yearly, monkeypatch):
    ut = cited_yearly
    body = await _cited_parity(db, ut, monkeypatch, CitedFilters(year_range=(2021, 2024)))
    by_value = {facet.value: facet for facet in body.facets.src}
    # S3 has no journals row: its label falls back to the cited work's
    # source_name; "none" keeps its fixed label.
    assert {v: by_value[v].label for v in by_value} == {
        S1: "Journal A",
        S2: "Journal B",
        S3: "Fallback Journal",
        "none": "none",
    }
    assert {v: by_value[v].count for v in by_value} == {S1: 4, S2: 2, S3: 2, "none": 1}
    units = {facet.value: facet.count for facet in body.facets.units}
    # w5 (2024) has no unit: its two references read as "none".
    assert units == {"Science": 5, "Health": 2, "none": 2}
    pubs = {facet.value: facet.count for facet in body.facets.pub}
    assert pubs == {PUB1: 6, PUB2: 2, "none": 1}
    assert {facet.value: facet.count for facet in body.facets.wtype} == {
        "article": 7,
        "book": 1,
        "none": 1,
    }
    # The deal and read facets read as yes/no: three references (the C1
    # facts) ride both the publishing deal and the read deal.
    assert {facet.value: facet.count for facet in body.facets.deal} == {"yes": 3, "no": 6}
    assert {facet.value: facet.count for facet in body.facets.read} == {"yes": 3, "no": 6}
    assert {facet.value: facet.count for facet in body.facets.oa} == {
        "gold": 3,
        "closed": 3,
        "bronze": 2,
        "green": 1,
    }
    assert {facet.value: facet.count for facet in body.facets.lic} == {"cc-by": 3, "none": 6}
    assert {facet.value: facet.count for facet in body.facets.field} == {
        "Physics": 4,
        "Chemistry": 2,
        "Materials": 2,
        "none": 1,
    }
    assert {facet.value: facet.count for facet in body.facets.imprint} == {
        PUB1: 3,
        PUB9: 1,
        "none": 5,
    }


def test_cited_default_summary_accepts_router_empty_tuples():
    """routers/cited.py builds unset multi-select filters as empty tuples
    rather than None; the fast-path gate must accept both shapes."""
    from journal_browser.models import Institution
    from journal_browser.routers.cited import cited_filters
    from journal_browser.services.cited.summary import _is_default_cited_summary

    inst = Institution(code="ut", name="UT")
    router_default = cited_filters(institution=inst, cy="2021-2023")
    assert _is_default_cited_summary(router_default, "references")
    assert not _is_default_cited_summary(router_default, "cited")
    filtered = cited_filters(institution=inst, cy="2021-2023", oa=["gold"])
    assert not _is_default_cited_summary(filtered, "references")


@requires_db
async def test_cited_src_facet_splits_none_sources_parity(db, cited_yearly, monkeypatch):
    """When multiple source_id=None rows carry distinct CitedWork.source_name
    labels, the yearly summary index must split and rank them identically to SQL."""
    ut = cited_yearly
    cw_a = CitedWork(w_id="W9001", source_id=None, source_name="Book Series Alpha")
    cw_b = CitedWork(w_id="W9002", source_id=None, source_name="Proceedings Beta")
    db.add_all([cw_a, cw_b])
    await db.flush()
    db.add_all(
        [
            _fact(ut.id, "w1", "W9001", 2022, 2020, source_id=None, oa_status="closed"),
            _fact(ut.id, "w2", "W9001", 2022, 2020, source_id=None, oa_status="closed"),
            _fact(ut.id, "w3", "W9002", 2023, 2020, source_id=None, oa_status="closed"),
        ]
    )
    await _rebuild_rollup(db, ut.id)
    await db.commit()

    body = await _cited_parity(db, ut, monkeypatch, CitedFilters(year_range=(2022, 2023)))
    src_counts = [(f.value, f.label, f.count) for f in body.facets.src]
    assert ("none", "Book Series Alpha", 2) in src_counts
    assert ("none", "Proceedings Beta", 1) in src_counts
