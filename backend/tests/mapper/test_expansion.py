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
        return self._search_pages.get(key, types.SimpleNamespace(results=[]))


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
        search_pages={"W100": types.SimpleNamespace(results=[citing_work])}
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
