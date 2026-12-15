"""harvest.py: the query-run job against a fake OpenAlex client."""

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from journal_browser.models import MapperArtifact, MapperProject, MapperProjectPaper
from journal_browser.services.mapper import harvest
from journal_browser.services.mapper.harvest import latest

from .helpers import oa_work

TREE = {"concepts": [{"id": "b1", "terms": [{"text": "renal", "mode": "stem"}]}]}
QUERY_STRING = "(renal)"


class FakePage:
    def __init__(self, results: list[Any], total: int, next_cursor: str | None) -> None:
        self.results = results
        self.total = total
        self.next_cursor = next_cursor


class FakeHarvestWorks:
    def __init__(self, pages: list[list[Any]], total: int) -> None:
        self.works = self  # the service calls client.works.search
        self.pages = pages
        self.total = total
        self.search_calls: list[dict[str, Any]] = []

    async def search(
        self, filters: Any = None, cursor: Any = None, page_size: Any = None, **kw: Any
    ) -> FakePage:
        self.search_calls.append({"filters": filters, "cursor": cursor, "page_size": page_size})
        # A rerun asks the same pages again; the HTTP cache serves them.
        index = min(len(self.search_calls) - 1, len(self.pages) - 1)
        results = self.pages[index]
        last = index >= len(self.pages) - 1
        return FakePage(results, self.total, None if last else f"c{index + 2}")


@pytest.fixture
def stub_handle() -> Any:
    seen: list[dict[str, Any]] = []
    handle = SimpleNamespace(id="job-test", progress=lambda **k: seen.append(k))
    handle.progress_calls = seen
    return handle


async def test_harvest_pages_stores_and_adds_candidates(db, monkeypatch, stub_handle) -> None:
    db.add(MapperProject(id="p-h", name="Harvest test"))
    await db.commit()
    page1 = [oa_work(), oa_work(id="W222", doi="10.1234/second", title="Second test")]
    page2 = [oa_work(id="W333", doi="10.1234/third", title="Third test", referenced_works=[])]
    fake = FakeHarvestWorks([page1, page2], total=3)

    async def _client(*a: Any, **k: Any) -> FakeHarvestWorks:
        return fake

    monkeypatch.setattr(harvest.mapper_clients, "openalex", _client)

    summary = await harvest.run(stub_handle, "p-h", TREE)
    assert summary["fetched"] == 3
    assert summary["added"] == 3
    assert summary["total"] == 3
    assert summary["round"] == 1
    assert summary["query_string"] == QUERY_STRING
    # one search call per page at the page size
    assert fake.search_calls[0]["cursor"] == "*"
    assert fake.search_calls[0]["page_size"] == harvest.PAGE_SIZE
    assert fake.search_calls[0]["filters"] == {
        "title_and_abstract.search": QUERY_STRING,
        "is_retracted": False,
    }
    assert fake.search_calls[1]["cursor"] == "c2"

    papers = (await db.execute(select(MapperProjectPaper))).scalars().all()
    assert len(papers) == 3
    for paper in papers:
        assert paper.state == "candidate"
        assert paper.round == 1
        assert paper.provenance[0]["via"] == "harvest"
        assert paper.provenance[0]["clause"] == QUERY_STRING
        assert paper.provenance[0]["source"] == "openalex"

    stored = await latest(db, "p-h")
    assert stored is not None
    assert stored["added"] == 3 and stored["fetched"] == 3
    assert len(stored["filter"]) == 2  # the query plus is_retracted


async def test_harvest_rerun_is_cheap_and_increments_round(db, monkeypatch, stub_handle) -> None:
    db.add(MapperProject(id="p-h", name="Harvest rerun"))
    await db.commit()
    fake = FakeHarvestWorks([[oa_work()]], total=1)

    async def _client(*a: Any, **k: Any) -> FakeHarvestWorks:
        return fake

    monkeypatch.setattr(harvest.mapper_clients, "openalex", _client)

    first = await harvest.run(stub_handle, "p-h", TREE)
    assert first["added"] == 1 and first["round"] == 1
    second = await harvest.run(stub_handle, "p-h", TREE)
    assert second["added"] == 0  # already a candidate
    assert second["round"] == 2
    papers = (await db.execute(select(MapperProjectPaper))).scalars().all()
    assert len(papers) == 1
    artifacts = (await db.execute(select(MapperArtifact))).scalars().all()
    assert len(artifacts) == 2


async def test_harvest_respects_limit(db, monkeypatch, stub_handle) -> None:
    db.add(MapperProject(id="p-h", name="Harvest limit"))
    await db.commit()
    page1 = [oa_work(), oa_work(id="W222", doi="10.1234/second", title="Second test")]
    fake = FakeHarvestWorks([page1, [oa_work(id="W333", doi="10.1234/t", title="T")]], total=3)

    async def _client(*a: Any, **k: Any) -> FakeHarvestWorks:
        return fake

    monkeypatch.setattr(harvest.mapper_clients, "openalex", _client)
    summary = await harvest.run(stub_handle, "p-h", TREE, limit=2)
    assert summary["fetched"] == 2
    assert len(fake.search_calls) == 1


async def test_harvest_empty_tree_fails(db, stub_handle) -> None:
    db.add(MapperProject(id="p-h", name="Harvest empty"))
    await db.commit()
    with pytest.raises(ValueError, match="empty"):
        await harvest.run(stub_handle, "p-h", {"concepts": []})
    assert await latest(db, "p-h") is None


async def test_harvest_latest_none_before_first_run(db) -> None:
    db.add(MapperProject(id="p-none", name="No harvest"))
    await db.commit()
    assert await latest(db, "p-none") is None
