"""Exact parity of the publication-year fast paths against the SQL paths
they replace: the publisher snapshot sliced from the per-year index vs
_snapshot_query(years) (n_works, topic masses incl. zero-mass tie-breaks,
facets), the journals works facet and institution_works top-N page vs a
full unoptimized query, and the funder UT counts folded per year vs
distinct counts (twin-id dedup within and across years).
"""

from typing import Any

import pytest

from conftest import journal_factory, requires_db
from journal_browser.harvest.denorm import BROWSE_EXCLUDED_SQL
from journal_browser.models import HarvestRun, InstitutionWorksStats, JournalFlags, Work, WorkFunder
from journal_browser.services import funders as funder_service
from journal_browser.services import publishers as publisher_service
from journal_browser.services.facets import (
    PublisherRow,
    publisher_facets,
    publisher_predicates,
    publisher_topic_facet,
)
from journal_browser.services.publishers import QUARTILES, TOPIC_FACET_LIMIT, TOPICS_PER_DETAIL
from journal_browser.services.search import OA_TYPES
from journal_browser.services.search import core as search_core
from journal_browser.services.search import facets as search_facets

START, END = 2020, 2024

#: issn -> (publisher, {year: pure_canon works}, [(topic label, count)],
#: flags works_count). Counts summing to 0 make a journal "legacy": all
#: its works land on the first label.
PUB_JOURNALS = {
    "PAAA-0001": (
        "AlphaPress",
        {2021: 10, 2023: 20},
        [("Oncology", 4), ("Cell Biology", 1)],
        30,
    ),
    # Zero-count legacy journal: works pile onto the first label.
    "PBBB-0002": ("BetaPress", {2022: 5}, [("Zoology", 0), ("Alchemy", 0)], 5),
    # Zero-count journal whose non-first label sorts first: the mass CTE
    # never sees "Alpha Studies" (only first labels enter), so the slice
    # must not pad it either — fallback_labels carries the mass-eligible
    # pool, not every label.
    "PCCC-0003": ("DeltaPress", {2022: 3}, [("Zeta Studies", 0), ("Alpha Studies", 0)], 3),
    # Browsable but without stats rows: works 0 in every range.
    "PDDD-0004": ("GammaPress", {}, [("Mining", 3)], 7),
    # Two journals, works only out of range: their labels tie at m=0 and
    # break by label ascending in every range that excludes 2021.
    "PEEE-0005": ("EpsPress", {2021: 4}, [("Ethology", 2), ("Botany", 2)], 4),
    "PEEE-0006": ("EpsPress", {2021: 4}, [("Cytology", 1), ("Botany", 1)], 4),
    "PFFF-0007": ("ZetaPress", {}, [("Geology", 2)], 5),
}

#: issn -> ({year: pure_canon works}, flags works_count); the flag count
#: mirrors the denormalized column (the full-window pure_canon sum).
SEARCH_JOURNALS = {
    "SAAA-0001": ({2023: 50}, 50),
    "SAAA-0002": ({2023: 40, 2021: 10}, 50),
    "SAAA-0003": ({2022: 30}, 30),
    "SAAA-0004": ({2024: 20}, 20),
    "SAAA-0005": ({2023: 20}, 20),
    # In-corpus but zero works inside the range below.
    "SBBB-0006": ({2021: 15}, 15),
    "SBBB-0007": ({2021: 15}, 15),
    # Browsable without stats rows at all (fixture-style flags-only row).
    "SCCC-0008": ({}, 7),
}

DEFAULT_FILTERS: dict[str, Any] = {
    "q": None,
    "deal": "any",
    "deal_id": None,
    "oa": None,
    "doaj": None,
    "quartile": None,
    "topic": None,
    "publisher": None,
    "has_apc": None,
    "has_works": None,
    "oa_types": None,
    "green_oa": None,
    "pub_type": None,
    "languages": None,
    "license": None,
    "scope_tag": None,
    "preserved": None,
    "funder_fit_value": None,
}


@pytest.fixture(autouse=True)
def _clear_year_snap_mem():
    """The in-memory year-slice LRU is keyed by (institution, epoch,
    range), which two tests in one process can share across a truncate;
    start and leave it empty (earlier modules seed different journals
    under the same institution id)."""
    publisher_service._YEAR_SNAP_MEM.clear()
    yield
    publisher_service._YEAR_SNAP_MEM.clear()


@pytest.fixture
async def corpus(db, institution_factory):
    """One ut institution carrying the publisher and search journal sets
    (window 2020-2024), browse_excluded denormalized as after a harvest."""
    ut = await institution_factory(code="ut", data_window_start=START, data_window_end=END)
    db.add_all(
        journal_factory(
            issn,
            title=f"Journal {issn}",
            search_text=f"Journal {issn}",
            publisher_name=publisher,
            topics=[{"display_name": label, "count": count} for label, count in topics],
        )
        for issn, (publisher, _w, topics, _c) in PUB_JOURNALS.items()
    )
    db.add_all(
        journal_factory(issn, title=f"Journal {issn}", search_text=f"Journal {issn}")
        for issn in SEARCH_JOURNALS
    )
    await db.flush()
    db.add_all(
        JournalFlags(
            institution_id=ut.id,
            issn_l=issn,
            works_count=works_count,
            works_window_plus=10,
        )
        for issn, (_p, _w, _t, works_count) in PUB_JOURNALS.items()
    )
    db.add_all(
        JournalFlags(
            institution_id=ut.id, issn_l=issn, works_count=works_count, works_window_plus=10
        )
        for issn, (_w, works_count) in SEARCH_JOURNALS.items()
    )
    db.add_all(
        InstitutionWorksStats(
            institution_id=ut.id,
            issn_l=issn,
            year=year,
            works_count=works_count,
            source="pure_canon",
        )
        for issn, by_year in (
            [(i, w) for i, (_p, w, _t, _c) in PUB_JOURNALS.items()]
            + [(i, w) for i, (w, _c) in SEARCH_JOURNALS.items()]
        )
        for year, works_count in by_year.items()
    )
    await db.flush()
    await db.execute(BROWSE_EXCLUDED_SQL, {"iid": ut.id})
    await db.commit()
    return ut


# ── Publishers ────────────────────────────────────────────────────────────


def _topics(entries) -> list[dict]:
    return sorted(
        ({"name": name, "n": float(n)} for name, n in entries),
        key=lambda t: (-t["n"], t["name"]),
    )


async def _sql_snapshot(db, iid: int, years: tuple[int, int]) -> dict[str, PublisherRow]:
    """The unoptimized reference: _snapshot_query(years) rows mapped to
    PublisherRows exactly the way the base snapshot builder maps them."""
    rows = (await db.execute(publisher_service._snapshot_query(iid, years))).all()
    out: dict[str, PublisherRow] = {}
    for r in rows:
        labels = frozenset(r.labels or ())
        out[r.name] = PublisherRow(
            name=r.name,
            n_journals=r.n_journals,
            n_works=int(r.n_works or 0),
            deal_journals=r.deal_journals,
            oa_counts={t: getattr(r, t) for t in OA_TYPES},
            quartile_counts={q.lower(): getattr(r, q.lower()) for q in QUARTILES},
            apc_journals=r.apc_journals,
            eur_min=float(r.eur_min) if r.eur_min is not None else None,
            eur_max=float(r.eur_max) if r.eur_max is not None else None,
            topics=_topics((r.topics or {}).items()),
            labels=labels,
            labels_lower=frozenset(lab.lower() for lab in labels),
            members_lower=frozenset(m.lower() for m in (r.members or ())),
            fallback_labels=tuple(sorted(set(r.fallback or ()))[:TOPICS_PER_DETAIL]),
        )
    return out


@requires_db
async def test_publisher_slice_matches_sql_snapshot(db, corpus):
    """The sliced snapshot reproduces _snapshot_query(years) bit for bit:
    n_works, the top-5 topic masses (positive weighting, zero-count first
    labels, zero-mass label ties) and the fallback pool."""
    base = await publisher_service._snapshot(db, corpus.id, None)
    assert set(base) == {p for p, *_ in PUB_JOURNALS.values()}
    # The pool excludes a zero-count journal's non-first labels.
    assert base["DeltaPress"].fallback_labels == ("Zeta Studies",)
    assert base["AlphaPress"].fallback_labels == ("Cell Biology", "Oncology")

    for years in [(START, END), (2022, END), (2021, 2021), (2023, 2023), (2024, END)]:
        sliced = await publisher_service._snapshot(db, corpus.id, years)
        reference = await _sql_snapshot(db, corpus.id, years)
        assert set(sliced) == set(reference), years
        for name, ref in reference.items():
            got = sliced[name]
            assert got.n_works == ref.n_works, (years, name)
            assert got.topics == ref.topics, (years, name)
            # Range-free attributes ride along unchanged.
            assert got.n_journals == ref.n_journals
            assert got.labels == ref.labels
            assert got.oa_counts == ref.oa_counts


@requires_db
async def test_publisher_search_matches_sql_facets(db, corpus):
    """search_publishers over a range (facets on, has_works off) returns
    the roster and facet set the SQL snapshot would produce: works sort,
    topics, has_works pair from the year-scoped rows, everything else
    identical to the unscoped facet entry."""
    years = (2022, END)
    result = await publisher_service.search_publishers(
        db, institution_id=corpus.id, include_facets=True, years=years
    )
    reference = await _sql_snapshot(db, corpus.id, years)
    preds = publisher_predicates(
        oa_types=None,
        deal="any",
        quartiles=None,
        topic=None,
        sizes=None,
        has_apc=None,
        has_works=None,
    )
    expected = publisher_facets(
        list(reference.values()), preds, quartiles=QUARTILES, oa_types=OA_TYPES
    )
    expected["topic"] = publisher_topic_facet(list(reference.values()), preds, TOPIC_FACET_LIMIT)
    assert result["facets"] == expected
    assert result["facets"]["has_works"] == {"true": 3, "false": 3}
    assert result["total"] == len(reference)
    # Roster: works desc, ties by name; items carry the year-scoped works
    # and topic masses.
    assert [i["name"] for i in result["items"]] == [
        "AlphaPress",
        "BetaPress",
        "DeltaPress",
        "EpsPress",
        "GammaPress",
        "ZetaPress",
    ]
    by_name = {i["name"]: i for i in result["items"]}
    assert by_name["AlphaPress"]["n_works"] == 20
    assert by_name["BetaPress"]["n_works"] == 5
    assert by_name["BetaPress"]["topics"] == [{"name": "Zoology", "n": 5.0}]
    # Delta's first label wins; "Alpha Studies" stays out (pool case).
    assert by_name["DeltaPress"]["topics"] == [{"name": "Zeta Studies", "n": 3.0}]
    assert by_name["EpsPress"]["n_works"] == 0
    assert [t["name"] for t in by_name["EpsPress"]["topics"]] == ["Botany", "Cytology", "Ethology"]
    assert all(t["n"] == 0.0 for t in by_name["EpsPress"]["topics"])

    # An active has_works filter takes the full facet path and must stay
    # identical to a SQL rebuild as well.
    filtered = await publisher_service.search_publishers(
        db, institution_id=corpus.id, has_works=True, include_facets=True, years=years
    )
    preds = publisher_predicates(
        oa_types=None,
        deal="any",
        quartiles=None,
        topic=None,
        sizes=None,
        has_apc=None,
        has_works=True,
    )
    expected = publisher_facets(
        list(reference.values()), preds, quartiles=QUARTILES, oa_types=OA_TYPES
    )
    expected["topic"] = publisher_topic_facet(list(reference.values()), preds, TOPIC_FACET_LIMIT)
    assert filtered["facets"] == expected
    assert [i["name"] for i in filtered["items"]] == ["AlphaPress", "BetaPress", "DeltaPress"]


# ── Journals ──────────────────────────────────────────────────────────────


@requires_db
async def test_journal_year_facets_match_sql(db, corpus):
    """facet_counts over a default-filtered range equals the unscoped set
    with the works facet swapped to the SQL variant-pass numbers."""
    years: dict[str, Any] = {"year_from": 2022, "year_to": END}
    base_kw: dict[str, Any] = {**DEFAULT_FILTERS, "institution_id": corpus.id}
    fast, total = await search_facets.facet_counts(db, **base_kw, **years)
    unscoped, unscoped_total = await search_facets.facet_counts(db, **base_kw)
    n_all = len(PUB_JOURNALS) + len(SEARCH_JOURNALS)
    assert total == unscoped_total == n_all
    assert {k: v for k, v in fast.items() if k != "works"} == {
        k: v for k, v in unscoped.items() if k != "works"
    }
    # Oracle: the works facet of a has_works query is the SQL variant pass
    # over the same base the fast path folds from the per-year index.
    oracle_kw: dict[str, Any] = {**base_kw, "has_works": True}
    oracle, _ = await search_facets.facet_counts(db, **oracle_kw, **years)
    assert fast["works"] == oracle["works"] == {"true": 8, "false": 7}
    # The same entry comes back cached.
    again, again_total = await search_facets.facet_counts(db, **base_kw, **years)
    assert (again, again_total) == (fast, total)


@requires_db
async def test_journal_page1_matches_unoptimized_query(db, corpus):
    """The ranged default browse page (fast top-N) matches a full SQL
    query of the same rows, and its cursor continues onto the same page 2
    the SQL query serves."""
    common: dict[str, Any] = {
        "institution_id": corpus.id,
        "sort": "institution_works",
        "limit": 3,
        "year_from": 2022,
        "year_to": END,
    }
    # Reference first, while the page-1 cache is still cold: has_apc=False
    # disables the fast path without changing membership (no priced
    # journals in the fixture).
    reference = await search_core.search_journals(db, **common, has_apc=False, include_facets=False)
    fast = await search_core.search_journals(db, **common, include_facets=True)
    assert [i["issn_l"] for i in fast["items"]] == ["SAAA-0001", "SAAA-0002", "SAAA-0003"]
    assert [i["issn_l"] for i in reference["items"]] == [i["issn_l"] for i in fast["items"]]
    assert [i["works"] for i in fast["items"]] == [50, 40, 30]
    assert fast["total"] == reference["total"] == len(PUB_JOURNALS) + len(SEARCH_JOURNALS)
    assert fast["fuzzy"] is False
    assert fast["next_cursor"] == reference["next_cursor"]
    assert fast["facets"]["works"] == {"true": 8, "false": 7}

    # The fast page's cursor continues onto exactly the SQL page 2.
    page2 = await search_core.search_journals(
        db, **common, has_apc=False, include_facets=False, cursor=fast["next_cursor"]
    )
    assert [i["issn_l"] for i in page2["items"]] == ["SAAA-0005", "SAAA-0004", "PAAA-0001"]
    assert [i["works"] for i in page2["items"]] == [20, 20, 20]
    cached = await search_core.search_journals(db, **common, include_facets=True)
    assert cached == fast

    # Too few in-range journals to prove the top set: the real query runs
    # and must agree with the SQL path.
    narrow = await search_core.search_journals(
        db,
        institution_id=corpus.id,
        sort="institution_works",
        limit=10,
        year_from=2023,
        year_to=END,
        include_facets=False,
    )
    sql_narrow = await search_core.search_journals(
        db,
        institution_id=corpus.id,
        sort="institution_works",
        limit=10,
        year_from=2023,
        year_to=END,
        include_facets=False,
        has_apc=False,
    )
    assert [i["issn_l"] for i in narrow["items"]] == [i["issn_l"] for i in sql_narrow["items"]]
    assert narrow["total"] == sql_narrow["total"]


# ── Funders ───────────────────────────────────────────────────────────────


def _work_row(inst_id: int, run_id: int, uuid: str, year: int) -> Work:
    return Work(
        institution_id=inst_id,
        pure_uuid=uuid,
        title=f"Work {uuid}",
        norm_title=f"work {uuid}",
        year=year,
        doi_normalized=f"10.0.0/{uuid}",
        work_type="info:eu-repo/semantics/article",
        journal_issn_l="SAAA-0001",
        first_seen_run=run_id,
        last_seen_run=run_id,
    )


@pytest.fixture
async def funded(db, corpus):
    """Works with funder credits: w1 (2021) credits twin ids F1 and F3 of
    canon funder 701 (one work, deduped), w0 (2020) and w2 (2023) credit
    F2 of canon funder 702. One id is stored with its full URL so the
    bare-id normalization keeps working."""
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    db.add_all(
        [
            _work_row(corpus.id, run.id, "w0", 2020),
            _work_row(corpus.id, run.id, "w1", 2021),
            _work_row(corpus.id, run.id, "w2", 2023),
        ]
    )
    db.add_all(
        [
            WorkFunder(
                institution_id=corpus.id,
                pure_uuid="w1",
                funder_openalex_id="https://openalex.org/F1",
                funder_name="Funder F1",
            ),
            WorkFunder(
                institution_id=corpus.id,
                pure_uuid="w1",
                funder_openalex_id="F3",
                funder_name="Funder F3",
            ),
            WorkFunder(
                institution_id=corpus.id,
                pure_uuid="w0",
                funder_openalex_id="F2",
                funder_name="Funder F2",
            ),
            WorkFunder(
                institution_id=corpus.id,
                pure_uuid="w2",
                funder_openalex_id="F2",
                funder_name="Funder F2",
            ),
        ]
    )
    await db.commit()
    return {"701": {"F1", "F3"}, "702": {"F2"}}


@requires_db
async def test_funder_ut_counts_match_distinct_across_ranges(db, corpus, funded):
    """Per-id and per-funder counts fold exactly like distinct counts:
    single-year ranges, a spanning range (additive, no work spans two
    years), an out-of-works range, and the default window."""
    twins = {701: funded["701"], 702: funded["702"]}
    by_id = await funder_service.ut_work_counts(db, corpus, (2021, 2021))
    assert by_id == {"F1": 1, "F3": 1}
    by_id = await funder_service.ut_work_counts(db, corpus, (2023, 2023))
    assert by_id == {"F2": 1}
    by_id = await funder_service.ut_work_counts(db, corpus, (2022, 2022))
    assert by_id == {}
    by_id = await funder_service.ut_work_counts(db, corpus, (START, END))
    assert by_id == {"F1": 1, "F3": 1, "F2": 2}
    by_id = await funder_service.ut_work_counts(db, corpus)
    assert by_id == {"F1": 1, "F3": 1, "F2": 2}

    by_funder = await funder_service.ut_funder_work_counts(db, corpus, twins, (2021, 2021))
    assert by_funder == {701: 1}  # w1 credits F1 and F3: counted once
    by_funder = await funder_service.ut_funder_work_counts(db, corpus, twins, (2023, 2023))
    assert by_funder == {702: 1}
    by_funder = await funder_service.ut_funder_work_counts(db, corpus, twins, (2022, 2022))
    assert by_funder == {}
    by_funder = await funder_service.ut_funder_work_counts(db, corpus, twins, (START, END))
    assert by_funder == {701: 1, 702: 2}
    # Spanning ranges sum the per-year distinct counts (additivity).
    singles = [
        await funder_service.ut_funder_work_counts(db, corpus, twins, (year, year))
        for year in range(START, END + 1)
    ]
    folded: dict[int, int] = {}
    for partial in singles:
        for fid, n in partial.items():
            folded[fid] = folded.get(fid, 0) + n
    assert folded == {701: 1, 702: 2}


@requires_db
async def test_search_core_defaults(db, corpus):
    """_is_default_browse: only the year range and eligibility toggles may
    differ from the landing view; any filter or a non-empty q is a
    different request shape (empty q is not; oa=False is an active
    filter)."""
    assert search_core._is_default_browse(DEFAULT_FILTERS)
    assert search_core._is_default_browse({**DEFAULT_FILTERS, "year_from": 2022, "year_to": 2024})
    assert search_core._is_default_browse({**DEFAULT_FILTERS, "q": ""})
    assert not search_core._is_default_browse({**DEFAULT_FILTERS, "q": "cancer"})
    assert not search_core._is_default_browse({**DEFAULT_FILTERS, "oa": False})
    assert not search_core._is_default_browse({**DEFAULT_FILTERS, "has_works": True})
    assert not search_core._is_default_browse({**DEFAULT_FILTERS, "deal": "covered"})
