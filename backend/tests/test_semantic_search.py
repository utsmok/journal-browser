"""Institution-scoped works search: mapping, cache, budget gate, fallback.

The OpenAlex client is faked (a works.search_scoped stub returning a stub
page), so no test touches the network or the real credit budget. Database
tests need Postgres on localhost:5433.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from bibliofabric.exceptions import ConfigurationError, RateLimitError
from sqlalchemy import update

from journal_browser.models import (
    Deal,
    DealInstitution,
    DealJournal,
    HarvestRun,
    Journal,
    OpenalexWork,
    SemanticSearchCache,
    Work,
)
from journal_browser.services.search import semantic as semantic_service


class FakePage:
    def __init__(self, results: list[Any], total: int | None = None):
        self.results = results
        self.total = total


class FakeWork:
    def __init__(self, w_id: str, doi: str | None = None, title: str = "A title"):
        self.id = f"https://openalex.org/{w_id}"
        self.doi = f"https://doi.org/{doi}" if doi else None
        self.title = title
        self.publication_year = 2023
        self.cited_by_count = 4
        self.open_access = None


class FakeWorksResource:
    """Records every search_scoped call; the test sets the response.
    ``fail_scopes`` lists scopes that raise ``fail_with`` instead."""

    def __init__(
        self,
        page: FakePage,
        *,
        fail_scopes: set[str] | None = None,
        fail_with: Exception | None = None,
    ):
        self.page = page
        self.fail_scopes = fail_scopes or set()
        self.fail_with = fail_with
        self.calls: list[dict[str, Any]] = []

    async def search_scoped(self, query: str, *, scope: str, filters: Any, page_size: int):
        self.calls.append({"query": query, "scope": scope, "filters": dict(filters)})
        if scope in self.fail_scopes and self.fail_with is not None:
            raise self.fail_with
        return self.page


class FakeClient:
    def __init__(self, works: FakeWorksResource):
        self.works = works


@pytest.fixture
def fake_client(monkeypatch) -> FakeWorksResource:
    works: FakeWorksResource = FakeWorksResource(
        FakePage([FakeWork("W1", "10.1234/mapped-id")], total=7)
    )
    client = FakeClient(works)

    async def _get():
        return client

    monkeypatch.setattr(semantic_service, "_get_client", _get)
    return works


@pytest.fixture
async def inst(db, institution_factory):
    inst = await institution_factory(code="ut", openalex_id="I94624287")
    await db.commit()
    return inst


@pytest.fixture
async def harvest_run(db) -> HarvestRun:
    run = HarvestRun(source="openalex", entity_type="works_stats", config_fingerprint="test")
    db.add(run)
    await db.commit()
    return run


@pytest.fixture
async def pure_work(db, inst, harvest_run) -> Work:
    work = Work(
        institution_id=inst.id,
        pure_uuid="pure-1",
        doi_normalized="10.1234/mapped-id",
        title="Pure twin",
        norm_title="pure twin",
        year=2022,
        first_seen_run=harvest_run.id,
        last_seen_run=harvest_run.id,
    )
    db.add(work)
    await db.commit()
    return work


@pytest.fixture
async def stored_works(db, inst):
    """One stored row matching the fake result by w_id, one by DOI."""
    rows = [
        OpenalexWork(
            institution_id=inst.id,
            w_id="W1",
            doi_normalized="10.1234/mapped-id",
            title="Stored title W1",
            year=2022,
            cited_by_count=10,
            oa_status="gold",
            venue_issn_l="0927-3387",
            venue_name="Stored venue",
        ),
        OpenalexWork(
            institution_id=inst.id,
            w_id="W9",
            doi_normalized="10.1234/only-doi",
            title="Stored title W9",
            year=2021,
            cited_by_count=2,
            oa_status="green",
            venue_issn_l="0927-3387",
            venue_name="Stored venue",
        ),
    ]
    db.add_all(rows)
    await db.commit()
    return rows


async def test_maps_by_w_id(db, client, inst, fake_client, stored_works):
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})).json()
    assert resp["available"] is True
    assert resp["cached"] is False
    assert resp["total"] == 7
    assert resp["attribution"]["source"] == "openalex"
    assert resp["attribution"]["caveat_codes"] == ["openalex-semantic-search"]
    assert len(resp["items"]) == 1
    item = resp["items"][0]
    assert item["mapped_via"] == "openalex_id"
    assert item["title"] == "Stored title W1"
    assert item["year"] == 2022
    assert item["in_pure"] is False
    assert item["venue_issn_l"] == "0927-3387"
    assert fake_client.calls == [
        {"query": "photons", "scope": "semantic", "filters": {"institutions.id": "I94624287"}}
    ]
    assert [j["issn_l"] for j in resp["journals"]] == ["0927-3387"]
    assert resp["journals"][0]["work_count"] == 1
    assert resp["journals"][0]["in_directory"] is False


async def test_pure_flag_set_on_doi_overlap(db, client, inst, fake_client, stored_works, pure_work):
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})).json()
    assert resp["items"][0]["in_pure"] is True


async def test_doi_fallback_when_no_w_id_match(db, client, inst, fake_client, stored_works):
    fake_client.page = FakePage([FakeWork("W404", "10.1234/only-doi")], total=1)
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "cells"})).json()
    item = resp["items"][0]
    assert item["mapped_via"] == "doi"
    assert item["title"] == "Stored title W9"


async def test_unmapped_result_stays_visible(db, client, inst, fake_client, stored_works):
    fake_client.page = FakePage([FakeWork("W777", "10.9999/unknown")], total=1)
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "cells"})).json()
    assert resp["unmapped"] == 1
    item = resp["items"][0]
    assert item["mapped_via"] is None
    assert item["venue_issn_l"] is None
    assert item["title"] == "A title"


async def test_cache_hit_skips_the_client(db, client, inst, fake_client, stored_works):
    first = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})).json()
    assert first["cached"] is False
    fake_client.calls.clear()
    # Whitespace and case must not split the cache key.
    second = (
        await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "  PHOTONS "})
    ).json()
    assert second["cached"] is True
    assert fake_client.calls == []
    assert second["items"][0]["mapped_via"] == "openalex_id"


async def test_expired_cache_row_is_a_miss(db, client, inst, fake_client, stored_works):
    await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})
    old = datetime.now(UTC) - timedelta(seconds=semantic_service.CACHE_TTL_SECONDS + 60)
    await db.execute(update(SemanticSearchCache).values(created_at=old))
    await db.commit()
    fake_client.calls.clear()
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})).json()
    assert resp["cached"] is False
    assert len(fake_client.calls) == 1


async def test_budget_spent_answers_without_a_call(db, client, inst, fake_client, monkeypatch):
    async def spent() -> float:
        return 0.0

    monkeypatch.setattr("journal_browser.harvest.common.openalex_credits_remaining", spent)
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})).json()
    assert resp["available"] is False
    assert resp["budget_exhausted"] is True
    assert resp["reason"]
    assert fake_client.calls == []


async def test_budget_spent_still_serves_fresh_cache(
    db, client, inst, fake_client, stored_works, monkeypatch
):
    await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})
    fake_client.calls.clear()

    async def spent() -> float:
        return 0.0

    monkeypatch.setattr("journal_browser.harvest.common.openalex_credits_remaining", spent)
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})).json()
    assert resp["available"] is True
    assert resp["cached"] is True
    assert fake_client.calls == []


async def test_missing_openalex_id_is_unavailable(db, client, institution_factory, fake_client):
    inst = await institution_factory(code="nox", openalex_id=None)
    await db.commit()
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})).json()
    assert resp["available"] is False
    assert resp["budget_exhausted"] is False
    assert fake_client.calls == []


async def test_semantic_disabled_falls_back_to_keyword(db, client, inst, monkeypatch, stored_works):
    works = FakeWorksResource(
        FakePage([FakeWork("W1", "10.1234/mapped-id")], total=7),
        fail_scopes={"semantic"},
        fail_with=ConfigurationError("scope not enabled"),
    )
    monkeypatch.setattr(semantic_service, "_get_client", _fake_getter(works))
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})).json()
    assert resp["scope"] == "title_and_abstract"
    assert resp["fallback_used"] is True
    assert [c["scope"] for c in works.calls] == ["semantic", "title_and_abstract"]
    assert resp["items"][0]["title"] == "Stored title W1"


async def test_daily_budget_429_answers_unavailable(db, client, inst, monkeypatch):
    works = FakeWorksResource(
        FakePage([]),
        fail_scopes={"semantic", "title_and_abstract"},
        fail_with=RateLimitError("Too Many Requests", body={"reason": "daily_budget"}),
    )
    monkeypatch.setattr(semantic_service, "_get_client", _fake_getter(works))
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})).json()
    assert resp["available"] is False
    assert resp["budget_exhausted"] is True


async def test_journal_directory_flag_and_deal_coverage(
    db, client, inst, fake_client, stored_works
):
    db.add(Journal(issn_l="0927-3387", title="Directory title", search_text="d", type="journal"))
    deal = Deal(consortium="UNL", status="current")
    db.add(deal)
    await db.flush()
    db.add(DealInstitution(deal_id=deal.id, institution_id=inst.id))
    db.add(DealJournal(deal_id=deal.id, issn="0927-3387", issn_l="0927-3387", source="jct"))
    await db.commit()
    resp = (await client.get(f"/api/v1/{inst.code}/search/works", params={"q": "photons"})).json()
    journal = resp["journals"][0]
    assert journal["in_directory"] is True
    assert journal["title"] == "Directory title"
    assert journal["deals"] == [{"publisher": None, "consortium": "UNL", "status": "current"}]


async def test_normalize_query_is_cache_stable():
    assert semantic_service.query_hash("Malaria  Vaccines ") == semantic_service.query_hash(
        "malaria vaccines"
    )


def _fake_getter(works: FakeWorksResource):
    client = FakeClient(works)

    async def _get():
        return client

    return _get


async def test_duplicate_cache_write_upserts(db, inst):
    """Two writes for the same query race the unique key; the upsert keeps
    the loser on the update branch instead of erroring."""
    await semantic_service._write_cache(db, inst.id, "k1", "semantic", [{"w_id": "W1"}], 1)
    await semantic_service._write_cache(
        db, inst.id, "k1", "semantic", [{"w_id": "W1"}, {"w_id": "W2"}], 2
    )
    from sqlalchemy import func, select

    (count,) = (
        await db.execute(
            select(func.count())
            .select_from(SemanticSearchCache)
            .where(
                SemanticSearchCache.institution_id == inst.id,
                SemanticSearchCache.query_hash == "k1",
            )
        )
    ).fetchone()
    assert count == 1
    cached = await semantic_service._read_cache(db, inst.id, "k1", "semantic")
    assert cached["total"] == 2
    assert len(cached["results"]) == 2
