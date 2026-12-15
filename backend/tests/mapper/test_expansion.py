"""Expansion rounds: local-first snowballing, edges, freshness replay."""

import types

import pytest

from journal_browser.models import (
    MapperCitationEdge,
    MapperExpansion,
    MapperProject,
    MapperProjectPaper,
    MapperWork,
)
from journal_browser.services.mapper import expansion, requestlog, works

from .helpers import FakeCanon, fused_work, make_canon_factory, oa_work


@pytest.fixture(autouse=True)
def _clean_log():
    requestlog.reset()
    yield
    requestlog.reset()


def _handle():
    """A job-handle stub: progress() must not hit the database in tests."""
    return types.SimpleNamespace(progress=lambda **_fields: None)


class _FakeOpenCitations:
    def __init__(self, references_by_doi=None, citations_by_doi=None):
        self._references = references_by_doi or {}
        self._citations = citations_by_doi or {}
        self.reference_calls: list[str] = []
        self.citation_calls: list[str] = []

    @property
    def index(self):
        index = self

        class _Index:
            async def references(self, doi):
                index.reference_calls.append(doi)
                return index._references.get(doi, [])

            async def citations(self, doi):
                index.citation_calls.append(doi)
                return index._citations.get(doi, [])

        return _Index()


class _FakeOpenAlexWorks:
    def __init__(self, reference_lines, search_pages):
        self._reference_lines = reference_lines
        self._search_pages = search_pages
        self.line_calls: list[str] = []
        self.search_calls: list = []

    async def reference_lines(self, work_id):
        self.line_calls.append(work_id)
        return self._reference_lines.get(work_id, [])

    async def search(self, filters=None, *, sort=None, page_size=None, select=None, **kwargs):
        self.search_calls.append(filters)
        key = str(getattr(filters, "cites", ""))
        return self._search_pages.get(key, types.SimpleNamespace(results=[], total=None))


class _FakeOpenAlexClient:
    def __init__(self, reference_lines=None, search_pages=None):
        self.works = _FakeOpenAlexWorks(reference_lines or {}, search_pages or {})


class _FakeS2:
    def __init__(self, results):
        self._results = results
        self.positives: list[str] | None = None
        self.negatives: list[str] | None = None

    @property
    def recommendations(self):
        rec = self

        class _Rec:
            async def for_list(self, positives, negatives=(), *, select=None, page_size=None):
                rec.positives = positives
                rec.negatives = list(negatives)
                return rec._results

        return _Rec()


def _s2_paper(doi: str | None):
    return types.SimpleNamespace(doi=doi)


def _oc_row(*dois: str, side: str):
    """A real bibliofabric OpenCitations row for a call on the core DOI.

    ``side="cited"`` is a references() hit (core cites the target),
    ``side="citing"`` a citations() hit (the target cites core)."""
    from bibliofabric.opencitations import Citation

    owner = "10.1234/core"
    if side == "cited":
        return Citation(oci="01-02", citing=f"doi:{owner}", cited=f"doi:{dois[0]}")
    return Citation(oci="01-02", citing=f"doi:{dois[0]}", cited=f"doi:{owner}")


async def _project_with_core(db, monkeypatch) -> MapperWork:
    project = MapperProject(id="p-exp", name="Exp")
    core = MapperWork(
        canonical_id="c-core",
        doi="10.1234/core",
        openalex_id="W100",
        title="Core paper",
        tier="full",
        referenced_openalex_ids=["W200"],
        related_openalex_ids=["W300"],
    )
    db.add_all([project, core])
    await db.commit()
    await projects_core(db, core.id)
    return core


async def projects_core(db, core_id: int) -> None:
    db.add(MapperProjectPaper(project_id="p-exp", work_id=core_id, state="core", round=0))
    await db.commit()


async def test_references_round_local_first_then_edges(db, monkeypatch) -> None:
    core = await _project_with_core(db, monkeypatch)

    cited_by_reflist = fused_work(id="W200", doi="10.1234/ref200")
    oc_cited = "10.1234/oc-cited"
    fake_canon = FakeCanon(
        [
            cited_by_reflist,
            fused_work(id="W201", doi="10.1234/line-doi"),
            fused_work(id="W202", doi=oc_cited),
        ]
    )
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake_canon))

    fake_openalex = _FakeOpenAlexClient(
        reference_lines={
            "W100": [
                types.SimpleNamespace(
                    raw_doi="10.1234/line-doi", raw_reference_string="x", work_id=None
                )
            ]
        }
    )
    fake_oc = _FakeOpenCitations(
        references_by_doi={"doi:10.1234/core": [_oc_row(oc_cited, side="cited")]}
    )

    from journal_browser.services.mapper import clients

    async def _openalex():
        return fake_openalex

    async def _oc():
        return fake_oc

    monkeypatch.setattr(clients, "openalex", _openalex)
    monkeypatch.setattr(clients, "opencitations", _oc)

    result = await expansion.expand(_handle(), db, "p-exp", "foundations", 1)
    assert result["selection"] == 1
    assert result["edges"] >= 2
    assert result["added"] >= 3  # W200 row, line DOI row, OC DOI row

    edges = (await db.execute(MapperCitationEdge.__table__.select())).fetchall()
    by_pair = {(row.citing_id, row.cited_id): row for row in edges}
    core_id = core.id
    # The reference-list edge (OpenAlex W200) and the raw-DOI line edge share the openalex source.
    assert any(
        row.citing_id == core_id and row.source == "openalex" and row.from_reference_list
        for row in edges
    )
    assert any(row.citing_id == core_id and row.source == "opencitations" for row in edges)
    assert by_pair

    rows = (await db.execute(MapperExpansion.__table__.select())).fetchall()
    assert {(row.direction, row.source) for row in rows} >= {
        ("references", "openalex"),
        ("references", "opencitations"),
    }

    # Rerun the round: freshness rows skip every fetch, the canon replays
    # offline, and nothing new is added.
    asked_before = len(fake_canon.asked)
    calls_before = len(fake_oc.reference_calls) + len(fake_openalex.works.line_calls)
    rerun = await expansion.expand(_handle(), db, "p-exp", "foundations", 1)
    assert rerun["added"] == 0
    assert len(fake_canon.asked) == asked_before
    assert len(fake_oc.reference_calls) + len(fake_openalex.works.line_calls) == calls_before


async def test_citing_round_caps_and_direction(db, monkeypatch) -> None:
    core = await _project_with_core(db, monkeypatch)
    fake_canon = FakeCanon([fused_work(id="W223", doi="10.1234/oc-citer")])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake_canon))

    citing_work = oa_work(id="W222", doi="10.1234/citer", cited_by_count=5)
    fake_openalex = _FakeOpenAlexClient(
        search_pages={"W100": types.SimpleNamespace(results=[citing_work], total=None)}
    )
    fake_oc = _FakeOpenCitations(
        citations_by_doi={"doi:10.1234/core": [_oc_row("10.1234/oc-citer", side="citing")]}
    )
    from journal_browser.services.mapper import clients

    async def _openalex():
        return fake_openalex

    async def _oc():
        return fake_oc

    monkeypatch.setattr(clients, "openalex", _openalex)
    monkeypatch.setattr(clients, "opencitations", _oc)

    result = await expansion.expand(_handle(), db, "p-exp", "new", 1)
    assert result["added"] >= 2
    edges = (await db.execute(MapperCitationEdge.__table__.select())).fetchall()
    assert any(row.cited_id == core.id and row.source == "openalex" for row in edges)
    assert any(row.cited_id == core.id and row.source == "opencitations" for row in edges)


async def test_related_round_needs_no_network(db, monkeypatch) -> None:
    await _project_with_core(db, monkeypatch)
    fake_canon = FakeCanon([fused_work(id="W300", doi="10.1234/related")])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake_canon))
    from journal_browser.services.mapper import clients

    class _NoFetch:
        """Any attribute access would mean a real fetch happened."""

        def __getattr__(self, name):
            raise AssertionError(f"related expansion fetched {name}")

    # works.lookup warms the OpenAlex client for budget accounting only;
    # the FakeCanon answers from the store without touching it.
    async def _warm():
        return _NoFetch()

    monkeypatch.setattr(clients, "openalex", _warm)
    monkeypatch.setattr(clients, "opencitations", _warm)

    result = await expansion.expand(_handle(), db, "p-exp", "similar", 1)
    assert result["added"] == 1
    assert fake_canon.asked  # the related id resolved through the canon
    edges = (await db.execute(MapperCitationEdge.__table__.select())).fetchall()
    assert edges == []  # related works are candidates, not citation edges


async def test_recommendations_round(db, monkeypatch) -> None:
    await _project_with_core(db, monkeypatch)
    excluded = MapperWork(
        canonical_id="c-excl",
        doi="10.1234/excluded",
        openalex_id="W400",
        title="Excluded paper",
        tier="full",
    )
    db.add(excluded)
    await db.flush()
    db.add(MapperProjectPaper(project_id="p-exp", work_id=excluded.id, state="excluded", round=0))
    await db.commit()

    fake_canon = FakeCanon([fused_work(id="W555", doi="10.1234/rec-1")])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake_canon))
    fake_s2 = _FakeS2([_s2_paper("10.1234/rec-1"), _s2_paper(None)])
    from journal_browser.services.mapper import clients

    async def _s2():
        return fake_s2

    monkeypatch.setattr(clients, "semanticscholar", _s2)

    result = await expansion.expand(_handle(), db, "p-exp", "recommendations", 1)
    assert result["added"] == 1  # the DOI-less recommendation cannot be projected
    assert fake_s2.positives == ["DOI:10.1234/core"]
    assert fake_s2.negatives == ["DOI:10.1234/excluded"]
    rows = (await db.execute(MapperExpansion.__table__.select())).fetchall()
    assert {(row.direction, row.source) for row in rows} == {("recommendations", "semanticscholar")}
    edges = (await db.execute(MapperCitationEdge.__table__.select())).fetchall()
    assert edges == []


class _FakeSearchPages:
    """search() answers one prepared page per call, in order, and
    records every call (the citing load-more and query modes)."""

    def __init__(self, pages):
        self._pages = list(pages)
        self.calls: list[dict] = []

    async def search(
        self, filters=None, *, sort=None, page=None, page_size=None, select=None, **kwargs
    ):
        self.calls.append({"filters": filters, "sort": sort, "page": page})
        if self._pages:
            return self._pages.pop(0)
        return types.SimpleNamespace(results=[], total=None)

    async def reference_lines(self, work_id):
        return []


class _FakeSearchClient:
    def __init__(self, pages):
        self.works = _FakeSearchPages(pages)


def _page(results, total=None):
    return types.SimpleNamespace(results=results, total=total)


async def _set_query_tree(db) -> None:
    from sqlalchemy import select

    from journal_browser.models import MapperProject

    project = (await db.execute(select(MapperProject))).scalar_one()
    project.query_tree = {
        "concepts": [
            {
                "id": "b1",
                "label": "Mock",
                "enabled": True,
                "terms": [
                    {
                        "id": "t1",
                        "text": "mock circulatory loop",
                        "field": "ta",
                        "mode": "phrase",
                        "enabled": True,
                    }
                ],
            }
        ]
    }
    await db.commit()


async def test_query_round_top_results(db, monkeypatch) -> None:
    await _project_with_core(db, monkeypatch)
    await _set_query_tree(db)

    fake_canon = FakeCanon([])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake_canon))
    fake_openalex = _FakeSearchClient(
        [
            _page(
                [
                    oa_work(id="W900", doi="10.1234/q1", title="Query hit one"),
                    oa_work(id="W901", doi="10.1234/q2", title="Query hit two"),
                ],
                total=5000,
            )
        ]
    )
    from journal_browser.services.mapper import clients

    async def _openalex():
        return fake_openalex

    monkeypatch.setattr(clients, "openalex", _openalex)
    monkeypatch.setattr(clients, "opencitations", _openalex)

    result = await expansion.expand(_handle(), db, "p-exp", "query", 1)
    assert result["added"] == 2
    assert result["edges"] == 0  # query results are candidates, not edges
    assert len(fake_openalex.works.calls) == 1
    assert fake_openalex.works.calls[0]["sort"] == "relevance_score:desc"

    rows = (await db.execute(MapperProjectPaper.__table__.select())).fetchall()
    query_rows = [row for row in rows if row.state == "candidate"]
    assert len(query_rows) == 2
    for row in query_rows:
        assert row.provenance[0]["via"] == "expansion"
        assert row.provenance[0]["direction"] == "query"
        assert row.provenance[0]["clause"] == '("mock circulatory loop")'

    expansions = (await db.execute(MapperExpansion.__table__.select())).fetchall()
    assert expansions == []  # no (query, ...) freshness row: CHECK constraint has no query value
    artifact = await expansion._load_explore_artifact(db, "p-exp", expansion.QUERY_ARTIFACT)
    assert artifact["n"] == 2 and artifact["queried_at"]

    # Rerun inside the freshness window: no second search call.
    await expansion.expand(_handle(), db, "p-exp", "query", 1)
    assert len(fake_openalex.works.calls) == 1


async def test_all_round_unions_all_modes(db, monkeypatch) -> None:
    core = await _project_with_core(db, monkeypatch)
    await _set_query_tree(db)

    fake_canon = FakeCanon(
        [
            fused_work(id="W200", doi="10.1234/ref200"),
            fused_work(id="W300", doi="10.1234/related"),
            fused_work(id="W223", doi="10.1234/oc-citer"),
            fused_work(id="W555", doi="10.1234/rec-1"),
        ]
    )
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake_canon))
    fake_openalex = _FakeSearchClient(
        [
            _page([oa_work(id="W222", doi="10.1234/citer")], total=4300),  # citing page 1
            _page([oa_work(id="W700", doi="10.1234/q1", title="Query hit")], total=10),  # query
        ]
    )
    fake_oc = _FakeOpenCitations(
        references_by_doi={"doi:10.1234/core": []},
        citations_by_doi={"doi:10.1234/core": [_oc_row("10.1234/oc-citer", side="citing")]},
    )
    fake_s2 = _FakeS2([_s2_paper("10.1234/rec-1")])
    from journal_browser.services.mapper import clients

    async def _openalex():
        return fake_openalex

    async def _oc():
        return fake_oc

    async def _s2():
        return fake_s2

    monkeypatch.setattr(clients, "openalex", _openalex)
    monkeypatch.setattr(clients, "opencitations", _oc)
    monkeypatch.setattr(clients, "semanticscholar", _s2)

    result = await expansion.expand(_handle(), db, "p-exp", "all", 1)
    assert result["added"] >= 5
    rows = (await db.execute(MapperProjectPaper.__table__.select())).fetchall()
    found = set()
    for row in rows:
        if row.state == "candidate":
            for entry in row.provenance:
                found.add((entry["direction"], entry["source"]))
    assert {
        ("references", "openalex"),
        ("citing", "openalex"),
        ("related", "openalex"),
        ("recommendations", "semanticscholar"),
        ("query", "openalex"),
    } <= found
    # The citing round recorded its cap-note stats.
    assert result["citing"] == {str(core.id): {"total": 4300, "loaded": 1}}


async def test_citing_load_more_and_cap_note(db, monkeypatch) -> None:
    core = await _project_with_core(db, monkeypatch)

    # Two full pages in the default round, one more page on load-more
    # (OpenAlex pages are dense: a page below 100 means the list ended).
    def full_page(prefix: str):
        return _page(
            [
                oa_work(
                    id=f"W9{prefix}{i:03d}", doi=f"10.1234/{prefix}{i}", cited_by_count=1000 - i
                )
                for i in range(100)
            ],
            total=4300,
        )

    fake_canon = FakeCanon([])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake_canon))
    fake_openalex = _FakeSearchClient([full_page("a"), full_page("b"), full_page("c")])
    fake_oc = _FakeOpenCitations()
    from journal_browser.services.mapper import clients

    async def _openalex():
        return fake_openalex

    async def _oc():
        return fake_oc

    monkeypatch.setattr(clients, "openalex", _openalex)
    monkeypatch.setattr(clients, "opencitations", _oc)

    first = await expansion.expand(_handle(), db, "p-exp", "new", 1)
    # The default round fills the 200 cap: two pages per selection work.
    assert len(fake_openalex.works.calls) == 2
    assert fake_openalex.works.calls[0]["page"] == 1
    assert first["citing"] == {str(core.id): {"total": 4300, "loaded": 200}}
    assert first["added"] == 200

    # Rerunning the finished round replays locally: no new calls.
    await expansion.expand(_handle(), db, "p-exp", "new", 1)
    assert len(fake_openalex.works.calls) == 2

    # Load more fetches the next page even inside the freshness window.
    more = await expansion.expand(_handle(), db, "p-exp", "new", 2, citing_page=3)
    assert len(fake_openalex.works.calls) == 3
    assert fake_openalex.works.calls[2]["page"] == 3
    assert more["citing"] == {str(core.id): {"total": 4300, "loaded": 300}}
    assert more["added"] == 100

    artifact = await expansion.load_citing_stats(db, "p-exp")
    assert artifact == {str(core.id): {"total": 4300, "loaded": 300}}


async def test_scope_filters_drop_out_of_range(db, monkeypatch) -> None:
    core = await _project_with_core(db, monkeypatch)
    fake_canon = FakeCanon(
        [
            fused_work(id="W300", doi="10.1234/old", publication_year=2010),
            fused_work(id="W301", doi="10.1234/new", publication_year=2024, type="preprint"),
            fused_work(id="W302", doi="10.1234/mid", publication_year=2022),
        ]
    )
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake_canon))
    from journal_browser.services.mapper import clients

    async def _warm():
        return None

    monkeypatch.setattr(clients, "openalex", _warm)
    monkeypatch.setattr(clients, "opencitations", _warm)

    # The core's related list: one too-old, one out-of-range-year future,
    # one in-range work.
    core_row = await db.get(MapperWork, core.id)
    core_row.related_openalex_ids = ["W300", "W301", "W302"]
    await db.commit()

    result = await expansion.expand(
        _handle(), db, "p-exp", "similar", 1, filters={"year_from": 2020, "year_to": 2023}
    )
    assert result["added"] == 1  # W302 only: W300 is too old, W301 out of range
    rows = (await db.execute(MapperProjectPaper.__table__.select())).fetchall()
    assert [row.state for row in rows].count("candidate") == 1

    # The work-type filter on a later round: the same range plus types
    # adds nothing new (the preprint fails both filters).
    result = await expansion.expand(
        _handle(),
        db,
        "p-exp",
        "similar",
        2,
        filters={"year_from": 2020, "year_to": 2023, "types": ["article"]},
    )
    assert result["added"] == 0
    rows = (await db.execute(MapperProjectPaper.__table__.select())).fetchall()
    assert [row.state for row in rows].count("candidate") == 1


def test_price_explore_call_mix() -> None:
    assert expansion.price_explore("foundations", 2) == {
        "action": "explore",
        "calls": {"single": 2},
        "usd": 0.0,
    }
    assert expansion.price_explore("new", 2)["calls"] == {"filter": 4}
    assert expansion.price_explore("similar", 3) == {
        "action": "explore",
        "calls": {},
        "usd": 0.0,
    }
    assert expansion.price_explore("query", 1)["calls"] == {"search": 1}
    mix = expansion.price_explore("all", 2)
    assert mix["calls"] == {"single": 2, "filter": 4, "search": 1}
    assert mix["usd"] == round(4 * 0.0001 + 0.001, 6)
