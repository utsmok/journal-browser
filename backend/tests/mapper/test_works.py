"""works.py: identity merge, freshness skip, projection, embeddings."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from bibliocanon.model import EntityKind
from bibliocanon.record import WorkFacts
from bibliocanon.store import Store
from bibliocanon.work import Work
from bibliofabric import BaseApiClient
from sqlalchemy import select

from journal_browser.models import MapperProject, MapperProjectPaper, MapperWork
from journal_browser.services.mapper import requestlog, works

from .helpers import FakeCanon, fused_work, make_canon_factory, oa_work


@pytest.fixture(autouse=True)
def _clean_log():
    requestlog.reset()
    yield
    requestlog.reset()


async def test_lookup_merges_two_ids_to_one_row(db, monkeypatch) -> None:
    """Same paper via DOI and OpenAlex id: canon returns one fused work;
    exactly one mapper_works row exists and both ids point at it."""
    fake = FakeCanon([fused_work()])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    out = await works.lookup(db, ["10.1234/mapper-test", "W1234567890"], tier="light")
    assert len(out) == 2
    assert out["10.1234/mapper-test"] == out["W1234567890"]
    rows = (await db.execute(select(MapperWork))).scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.doi == "10.1234/mapper-test"
    assert row.openalex_id == "W1234567890"
    assert row.title == "A mapper test work"
    assert row.year == 2023
    assert row.cited_by.get("openalex") == 42
    assert "openalex" in row.sources
    assert row.referenced_openalex_ids == ["W999000001"]
    assert row.per_source["openalex"]["abstract"] is True
    assert row.per_source["openalex"]["cited_by"] == 42
    assert fake.asked  # the canon was actually consulted


async def test_preexisting_rows_merge_into_one(db, monkeypatch) -> None:
    """Rows holding doi and openalex id separately collapse into the
    oldest row; project papers re-point to it."""
    db.add(MapperProject(id="p-merge", name="M"))
    stale = datetime.now(UTC) - timedelta(days=60)
    row_a = MapperWork(
        canonical_id="c-a",
        doi="10.1234/mapper-test",
        title="old a",
        tier="light",
        fetched_at=stale,
    )
    row_b = MapperWork(
        canonical_id="c-b",
        openalex_id="W1234567890",
        title="old b",
        tier="light",
        fetched_at=stale,
    )
    db.add_all([row_a, row_b])
    await db.flush()
    paper = MapperProjectPaper(project_id="p-merge", work_id=row_b.id, state="core", round=1)
    db.add(paper)
    await db.commit()
    keep_id = sorted([row_a.id, row_b.id])[0]

    fake = FakeCanon([fused_work()])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    out = await works.lookup(db, ["10.1234/mapper-test", "W1234567890"], tier="light")

    rows = (await db.execute(select(MapperWork))).scalars().all()
    assert [r.id for r in rows] == [keep_id]
    assert out["10.1234/mapper-test"] == keep_id
    assert out["W1234567890"] == keep_id
    paper = await db.get(MapperProjectPaper, ("p-merge", keep_id))
    assert paper is not None and paper.state == "core"


async def test_fresh_light_row_skips_refetch(db, monkeypatch) -> None:
    row = MapperWork(
        canonical_id="c-fresh",
        openalex_id="W1234567890",
        title="fresh",
        tier="light",
        fetched_at=datetime.now(UTC),
    )
    db.add(row)
    await db.commit()
    fake = FakeCanon([])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    out = await works.lookup(db, ["W1234567890"], tier="light")
    assert out == {"W1234567890": row.id}
    assert fake.asked == []  # fresh: no ask


async def test_light_row_still_refetched_for_full_tier(db, monkeypatch) -> None:
    row = MapperWork(
        canonical_id="c-t",
        openalex_id="W1234567890",
        title="light only",
        tier="light",
        fetched_at=datetime.now(UTC),
    )
    db.add(row)
    await db.commit()
    fake = FakeCanon([fused_work()])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    await works.lookup(db, ["W1234567890"], tier="full")
    assert fake.asked  # light does not cover full


async def test_lookup_tolerates_failed_resolutions(db, monkeypatch) -> None:
    fake = FakeCanon([])  # every id comes back with failures, no entity
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    out = await works.lookup(db, ["10.1234/unknown-work"], tier="light")
    assert out == {}


async def test_lookup_skips_unparseable_ids(db, monkeypatch) -> None:
    fake = FakeCanon([fused_work()])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    out = await works.lookup(db, ["not an id at all", "W1234567890"], tier="light")
    assert set(out) == {"W1234567890"}


async def test_upsert_openalex_projects_search_results(db) -> None:
    out = await works.upsert_openalex(db, [oa_work(), oa_work(id="W222", doi="10.2345/other")])
    assert set(out) == {"W1234567890", "W222"}
    rows = (await db.execute(select(MapperWork))).scalars().all()
    assert len(rows) == 2
    stored = works.canon_store()
    records = stored.records_by_keys(
        [
            (
                "openalex",
                EntityKind.WORK,
                "W1234567890",
            )
        ]
    )
    assert records
    facts = records[0].facts
    assert isinstance(facts, WorkFacts)
    assert facts.title == "A mapper test work"


async def test_ensure_embeddings_hashes_and_stores(db, monkeypatch) -> None:
    row = MapperWork(canonical_id="c-e", title="t", abstract="a", tier="light")
    db.add(row)
    await db.commit()

    async def fake_embed(texts):
        return [[0.5] * 384 for _ in texts]

    monkeypatch.setattr(works, "embed_texts", fake_embed)
    await works.ensure_embeddings(db, [row.id])
    await db.refresh(row)
    assert row.embedding is not None
    assert len(row.embedding) == 384
    assert row.embedding_text_hash
    second = works._text_hash(works._passage_of(row))
    assert row.embedding_text_hash == second
    # Unchanged text: no re-embed.
    calls = []

    async def counting_embed(texts):
        calls.append(texts)
        return [[0.5] * 384 for _ in texts]

    monkeypatch.setattr(works, "embed_texts", counting_embed)
    await works.ensure_embeddings(db, [row.id])
    assert calls == []


def test_tier_sources_opt_in_settings() -> None:
    assert works.tier_sources("light") == ["openalex"]
    # A project without the opt-in keys gets only the four default sources.
    assert works.tier_sources("full") == ["openalex", "crossref", "openaire", "datacite"]
    assert works.tier_sources(
        "full",
        {
            "europepmc": True,
            "pubmed": True,
            "icite": True,
            "rxiv": True,
            "dblp": True,
            "zenodo": True,
            "semanticscholar": True,
        },
    ) == [
        "openalex",
        "crossref",
        "openaire",
        "datacite",
        "europepmc",
        "pubmed",
        "icite",
        "rxiv",
        "dblp",
        "zenodo",
        "semanticscholar",
    ]
    assert works.tier_sources("full", {"europepmc": True})[-1] == "europepmc"
    assert works.tier_sources("light", {"europepmc": True, "pubmed": True}) == ["openalex"]
    assert works.tier_sources("full", {"pubmed": False, "dblp": 1}) == [
        "openalex",
        "crossref",
        "openaire",
        "datacite",
    ]


async def _no_client(*_a, **_k):  # pragma: no cover - seam stub
    return None


# --- per-source enrichment fields (fwci, percentiles, DataCite related) ---


def _datacite_record(doi: str, related: list[dict[str, str]]):
    from bibliocanon.adapters.work.datacite import to_record as datacite_to_record
    from bibliofabric.datacite import DataCiteDoi

    model = DataCiteDoi(id=doi, doi=doi, relatedIdentifiers=related)
    return datacite_to_record(model, fetched_at=datetime.now(UTC))


def test_per_source_carries_fwci_percentile() -> None:
    work = fused_work(fwci=1.4, citation_normalized_percentile={"value": 0.83})
    fields = works._fields_of(work)
    assert fields["per_source"]["openalex"]["fwci"] == 1.4
    assert fields["per_source"]["openalex"]["percentile"] == 0.83


def test_per_source_keeps_datacite_related_identifiers() -> None:
    """A DataCite record's relatedIdentifiers land under datacite; the
    OpenAlex record's version link must not leak into them."""
    oa_record = _openalex_record(oa_work(doi="10.1234/with-ds", ids={"arxiv": "2401.00001"}))
    ds_record = _datacite_record(
        "10.1234/with-ds",
        [
            {
                "relatedIdentifier": "10.1234/dataset-1",
                "relatedIdentifierType": "DOI",
                "relationType": "IsSupplementTo",
            }
        ],
    )
    from bibliocanon.fusion import fuse

    store = works.canon_store()
    store.add_records([oa_record, ds_record])
    store.commit()
    fused = fuse(
        store.records_by_keys(
            [
                ("openalex", EntityKind.WORK, "W1234567890"),
                ("datacite", EntityKind.WORK, "10.1234/with-ds"),
            ]
        )
    )
    work = fused[0]
    assert isinstance(work, Work)
    per_source = works._per_source(work)
    related = per_source["datacite"]["related"]
    assert related == [
        {"relation": "IsSupplementTo", "scheme": "doi", "value": "10.1234/dataset-1"}
    ]
    assert "related" not in per_source.get("openalex", {})


def _openalex_record(work):
    from bibliocanon.adapters.work.openalex import to_record as openalex_to_record

    return openalex_to_record(work, fetched_at=datetime.now(UTC))


# --- enrichment calls (mocked clients) ---


class _FakeIcitePubs:
    def __init__(self) -> None:
        self.asked: list[str] = []

    async def get(self, pmid: str):
        self.asked.append(pmid)
        from bibliofabric.icite import Publication

        return Publication(
            relative_citation_ratio=2.5,
            nih_percentile=88.0,
            citation_count=30,
            expected_citations_per_year=12.0,
        )


class _FakeIcite:
    def __init__(self) -> None:
        self.pubs = _FakeIcitePubs()


class _FakeDataciteDois:
    def __init__(self) -> None:
        self.asked: list[str] = []

    async def get(self, doi: str):
        self.asked.append(doi)
        from bibliofabric.datacite import DataCiteDoi

        return DataCiteDoi(
            id=doi,
            doi=doi,
            relatedIdentifiers=[
                {
                    "relatedIdentifier": "10.1234/ds-x",
                    "relatedIdentifierType": "DOI",
                    "relationType": "IsSupplementTo",
                }
            ],
        )


class _FakeDatacite:
    def __init__(self) -> None:
        self.dois = _FakeDataciteDois()


async def _row_with_ids(db, **overrides):
    fields = {
        "canonical_id": "c-enrich",
        "title": "Enrichment test",
        "doi": "10.1234/enrich-me",
        "pmid": "32197585",
        "tier": "full",
        "sources": ["openalex"],
    }
    fields.update(overrides)
    row = MapperWork(**fields)
    db.add(row)
    await db.commit()
    return row


async def test_enrich_stores_icite_and_datacite(db, monkeypatch) -> None:
    row = await _row_with_ids(db)
    icite, datacite = _FakeIcite(), _FakeDatacite()

    async def _icite():
        return icite

    async def _datacite():
        return datacite

    monkeypatch.setattr(works.mapper_clients, "icite", _icite)
    monkeypatch.setattr(works.mapper_clients, "datacite", _datacite)
    out = await works.enrich(db, row.id)
    assert out is not None
    assert icite.pubs.asked == ["32197585"]
    assert datacite.dois.asked == ["10.1234/enrich-me"]
    assert out.per_source["icite"] == {
        "rcr": 2.5,
        "nih_percentile": 88.0,
        "cited_by": 30,
        "expected_citations": 12.0,
    }
    assert out.per_source["datacite"]["related"] == [
        {"relation": "IsSupplementTo", "scheme": "doi", "value": "10.1234/ds-x"}
    ]


async def test_enrich_skips_datacite_when_stored(db, monkeypatch) -> None:
    row = await _row_with_ids(db, sources=["openalex", "datacite"])
    icite, datacite = _FakeIcite(), _FakeDatacite()

    async def _icite():
        return icite

    async def _datacite():
        return datacite

    monkeypatch.setattr(works.mapper_clients, "icite", _icite)
    monkeypatch.setattr(works.mapper_clients, "datacite", _datacite)
    out = await works.enrich(db, row.id)
    assert datacite.dois.asked == []
    assert out is not None
    assert "datacite" not in out.per_source
    assert out.per_source["icite"]["rcr"] == 2.5


async def test_enrich_tolerates_client_failures(db, monkeypatch) -> None:
    row = await _row_with_ids(db)

    async def _boom():
        raise RuntimeError("down")

    async def _none():
        return None

    monkeypatch.setattr(works.mapper_clients, "icite", _boom)
    monkeypatch.setattr(works.mapper_clients, "datacite", _none)
    out = await works.enrich(db, row.id)
    assert out is not None
    assert out.per_source == {}


# --- inspector network: merged confidence and version roll-up ---


async def _three_rows(db, monkeypatch):
    """Preprint (2022), its version of record (2023, DataCite IsVersionOf
    link) and an unrelated paper; all three as mapper_works rows."""
    from bibliocanon.fusion import fuse

    pre_oa = _openalex_record(oa_work(id="W1", doi="10.1234/preprint", publication_year=2022))
    pre_dc = _datacite_record("10.1234/preprint", [])
    vor_oa = _openalex_record(oa_work(id="W2", doi="10.1234/vor", publication_year=2023))
    vor_dc = _datacite_record(
        "10.1234/vor",
        [
            {
                "relatedIdentifier": "10.1234/preprint",
                "relatedIdentifierType": "DOI",
                "relationType": "IsVersionOf",
            }
        ],
    )
    other_oa = _openalex_record(oa_work(id="W3", doi="10.1234/other"))
    store = works.canon_store()
    store.add_records([pre_oa, pre_dc, vor_oa, vor_dc, other_oa])
    store.commit()
    fused = fuse(
        store.records_by_keys(
            [
                ("openalex", EntityKind.WORK, "W1"),
                ("openalex", EntityKind.WORK, "W2"),
                ("openalex", EntityKind.WORK, "W3"),
            ]
        )
    )
    from bibliocanon.work import Work

    fake = FakeCanon([work for work in fused if isinstance(work, Work)])
    monkeypatch.setattr(works, "make_canon", make_canon_factory(fake))
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    out = await works.lookup(db, ["10.1234/preprint", "10.1234/vor", "10.1234/other"], tier="full")
    return out["10.1234/preprint"], out["10.1234/vor"], out["10.1234/other"]


async def test_inspector_network_confidence_and_versions(db, monkeypatch) -> None:
    from journal_browser.services.mapper import edges as edges_service

    pre, vor, other = await _three_rows(db, monkeypatch)
    # The same pair seen by two sources: one observation read the
    # reference list, one came from a citation list.
    await edges_service.record(
        db,
        [(pre, other, "openalex", True), (vor, other, "crossref", False)],
    )
    report = await edges_service.inspector_network(db, other)
    # The preprint edge rolled onto the version of record, so one edge
    # found by 2 sources remains.
    assert report["edges"] == [
        {
            "citing": vor,
            "cited": other,
            "sources": ["crossref", "openalex"],
            "from_reference_list": True,
        }
    ]
    groups = report["versions"]
    assert len(groups) == 1
    group = groups[0]
    assert group["primary"] == vor
    assert set(group["member_ids"]) == {pre, vor}
    primary = next(m for m in group["members"] if m["primary"])
    assert primary["work_id"] == vor
    # The edge inside one group (preprint citing its own record) is gone;
    # the cross-version edge survives, rolled onto the record of record.
    await edges_service.record(db, [(pre, vor, "openalex", False)])
    rolled = await edges_service.inspector_network(db, pre)
    assert [(edge["citing"], edge["cited"]) for edge in rolled["edges"]] == [(vor, other)]


async def test_inspector_network_without_edges(db, monkeypatch) -> None:
    from journal_browser.services.mapper import edges as edges_service

    pre, _vor, _other = await _three_rows(db, monkeypatch)
    report = await edges_service.inspector_network(db, pre)
    assert report["edges"] == []
    assert len(report["versions"]) == 1


def test_freshness_days_project_override() -> None:
    assert works.freshness_days({"freshness_days": 7}) == 7
    assert works.freshness_days({}) == works.get_settings().mapper_freshness_days
    assert works.freshness_days(None) == works.get_settings().mapper_freshness_days
    assert works.freshness_days({"freshness_days": 0}) == works.get_settings().mapper_freshness_days


class _StubClient(BaseApiClient):
    """A bibliocanon-compatible client without HTTP machinery: the canon's
    resolver only accepts BaseApiClient instances, its fetchers only touch
    the resource attributes set below."""

    def __init__(self, **resources: Any) -> None:
        self._response_listeners: list[Any] = []
        self._cache_hit_listeners: list[Any] = []
        for name, resource in resources.items():
            setattr(self, name, resource)


def _stub_openalex() -> Any:
    """OpenAlex client stub: one DOI answers with the oa_work model."""

    async def batch_get(values: Any, field: str | None = None) -> dict[str, Any]:
        return {value: oa_work() for value in values}

    return _StubClient(works=SimpleNamespace(batch_get=batch_get))


def _stub_semanticscholar() -> Any:
    """Semantic Scholar client stub: every paper lookup answers 403."""

    async def get(_pid: str) -> None:
        request = httpx.Request("GET", "https://api.semanticscholar.org/graph/v1/papers/x")
        response = httpx.Response(403, request=request)
        raise httpx.HTTPStatusError("403 Forbidden", request=request, response=response)

    return _StubClient(papers=SimpleNamespace(get=get))


def _offline_clients() -> dict[str, Any]:
    """The remaining full-tier sources answer cleanly empty (a DOI query
    gives them nothing); datacite's per-id fetch raises instead, the one
    shape its fetcher cannot answer empty."""

    async def batch_by_doi(_pids: Any) -> dict[str, Any]:
        return {}

    async def by_ids(_ids: list[str]) -> list[Any]:
        return []

    async def by_doi(_value: str) -> list[Any]:
        return []

    async def search(**_kwargs: Any) -> Any:
        return SimpleNamespace(results=[])

    async def doi_get(_value: str) -> Any:
        raise RuntimeError("stub: datacite offline")

    return {
        "crossref": _StubClient(works=SimpleNamespace(batch_get_by_doi=batch_by_doi)),
        "openaire": _StubClient(research_products=SimpleNamespace(batch_get_by_doi=batch_by_doi)),
        "pubmed": _StubClient(records=SimpleNamespace(by_ids=by_ids)),
        "icite": _StubClient(pubs=SimpleNamespace(batch_get_by_pmid=batch_by_doi)),
        "rxiv": _StubClient(details=SimpleNamespace(by_doi=by_doi)),
        "dblp": _StubClient(publications=SimpleNamespace(search=search)),
        "zenodo": _StubClient(records=SimpleNamespace(search=search)),
        "datacite": _StubClient(dois=SimpleNamespace(get=doi_get)),
    }


async def test_full_tier_failing_optin_source_does_not_break_the_resolve(
    db, monkeypatch, tmp_path
) -> None:
    """A full-tier lookup runs all opt-in sources; one failing source
    (Semantic Scholar answering 403 anonymously) is recorded as a stored
    failed ask while the OpenAlex answer still fuses into a row."""
    monkeypatch.setattr(works, "canon_store", lambda: Store(tmp_path / "canon.sqlite"))
    settings = {
        "pubmed": True,
        "icite": True,
        "rxiv": True,
        "dblp": True,
        "zenodo": True,
        "semanticscholar": True,
    }
    stubs = {
        "openalex": _stub_openalex(),
        "semanticscholar": _stub_semanticscholar(),
        **_offline_clients(),
    }
    for source, client in stubs.items():

        async def _getter(_client=client):
            return _client

        monkeypatch.setattr(works.mapper_clients, source, _getter)
    out = await works.lookup(db, ["10.1234/mapper-test"], tier="full", settings=settings)
    assert out.keys() == {"10.1234/mapper-test"}
    row = await db.get(MapperWork, out["10.1234/mapper-test"])
    assert row.title == "A mapper test work"
    assert row.tier == "full"
    store = works.canon_store()
    ask = store.latest_ask("semanticscholar", "doi", "10.1234/mapper-test", entity="work")
    assert ask is not None and ask.outcome == "failed"
