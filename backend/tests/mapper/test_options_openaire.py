"""Optional-model endpoints and shared helpers: CORE full text, the
OpenAIRE funding block, model availability, and the synonyms gate."""

from types import SimpleNamespace

import pytest
from bibliofabric.openaire.models.research_product import ProductProject

from journal_browser.config import reset_settings_cache
from journal_browser.models import MapperProjectPaper, MapperWork
from journal_browser.services.mapper import entities, options, projects_openaire


@pytest.fixture
async def mapper_client(client, monkeypatch):
    monkeypatch.setenv("JB_ENABLE_MAPPER", "true")
    reset_settings_cache()
    yield client
    reset_settings_cache()


async def _make_project(client, settings: dict | None = None) -> str:
    body = {"name": "options probe"}
    if settings:
        body["settings"] = settings
    r = await client.post("/api/v1/mapper/projects", json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


class FakeWorks:
    def __init__(self, results):
        self._results = results
        self.queries: list[str] = []

    async def search_post(self, *, query, page_size=None, **_kwargs):
        self.queries.append(query)
        return SimpleNamespace(results=self._results)


def _core_client(results) -> SimpleNamespace:
    return SimpleNamespace(works=FakeWorks(results))


async def test_core_fulltext_takes_first_with_text(monkeypatch) -> None:
    results = [
        SimpleNamespace(id=7, full_text=None, download_url="u7"),
        SimpleNamespace(id=9, full_text="Full text body", download_url="u9"),
    ]
    fake = _core_client(results)

    async def _fake_core():
        return fake

    monkeypatch.setattr(options.clients, "core", _fake_core)
    out = await options.core_fulltext("10.1234/one")
    assert out == {"core_id": 9, "text": "Full text body", "url": "u9", "project_id": None}
    assert fake.works.queries == ['"10.1234/one"']
    assert fake.works.queries[0].startswith('"')


async def test_core_fulltext_none_when_unavailable(monkeypatch) -> None:
    fake = _core_client([SimpleNamespace(id=3, full_text=None, download_url=None)])

    async def _fake_core():
        return fake

    monkeypatch.setattr(options.clients, "core", _fake_core)
    assert await options.core_fulltext("10.1234/none") is None

    async def _broken():
        raise RuntimeError("no key")

    monkeypatch.setattr(options.clients, "core", _broken)
    assert await options.core_fulltext("10.1234/none") is None
    assert await options.core_fulltext(None, title=None) is None


async def test_openaire_projects_for_included_works(mapper_client, db, monkeypatch) -> None:
    pid = await _make_project(mapper_client)
    included = MapperWork(canonical_id="c-i", doi="10.1234/inc", title="Included", tier="full")
    candidate = MapperWork(canonical_id="c-c", doi="10.1234/cand", title="Candidate", tier="light")
    no_doi = MapperWork(canonical_id="c-n", doi=None, title="No doi", tier="full")
    db.add_all([included, candidate, no_doi])
    await db.commit()
    db.add_all(
        [
            MapperProjectPaper(project_id=pid, work_id=included.id, state="included"),
            MapperProjectPaper(project_id=pid, work_id=candidate.id, state="candidate"),
            MapperProjectPaper(project_id=pid, work_id=no_doi.id, state="included"),
        ]
    )
    await db.commit()

    record = SimpleNamespace(
        projects=[
            ProductProject(
                id="oeso100001", code="101000001", acronym="OOC", title="Organ-on-chip", funder="EC"
            )
        ]
    )
    seen: list[dict] = []

    class FakeOpenAire:
        class _RP:
            async def first(self, filters, *, on_error="raise", failures=None, page_size=1):
                seen.append(dict(filters))
                return record if filters["pids.value"] == "10.1234/inc" else None

        research_products = _RP()

    async def _fake_openaire():
        return FakeOpenAire()

    monkeypatch.setattr(projects_openaire.clients, "openaire", _fake_openaire)
    r = await mapper_client.get(f"/api/v1/mapper/projects/{pid}/openaire/projects")
    assert r.status_code == 200, r.text
    out = r.json()
    assert seen == [{"pids.value": "10.1234/inc"}]  # candidates and doi-less works skipped
    assert out["projects"] == [
        {
            "id": "oeso100001",
            "code": "101000001",
            "acronym": "OOC",
            "title": "Organ-on-chip",
            "funder": "EC",
            "work_ids": [included.id],
        }
    ]
    assert out["works"] == {str(included.id): ["oeso100001"]}
    assert out["missing"] == [no_doi.id]


async def test_openaire_single_work_filter(mapper_client, db, monkeypatch) -> None:
    pid = await _make_project(mapper_client)
    first = MapperWork(canonical_id="c-1", doi="10.1234/first", title="First", tier="full")
    second = MapperWork(canonical_id="c-2", doi="10.1234/second", title="Second", tier="full")
    db.add_all([first, second])
    await db.commit()
    db.add_all(
        [
            MapperProjectPaper(project_id=pid, work_id=first.id, state="included"),
            MapperProjectPaper(project_id=pid, work_id=second.id, state="included"),
        ]
    )
    await db.commit()

    class FakeOpenAire:
        class _RP:
            async def first(self, filters, **_kwargs):
                return None

        research_products = _RP()

    async def _fake_openaire():
        return FakeOpenAire()

    monkeypatch.setattr(projects_openaire.clients, "openaire", _fake_openaire)
    r = await mapper_client.get(
        f"/api/v1/mapper/projects/{pid}/openaire/projects", params={"work_id": first.id}
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["projects"] == []
    assert out["missing"] == [first.id]


async def test_options_status_and_synonyms_gate(mapper_client) -> None:
    pid = await _make_project(mapper_client)
    status = (await mapper_client.get(f"/api/v1/mapper/projects/{pid}/options/status")).json()
    assert status["sapbert"]["available"] is True
    assert status["sapbert"]["needs_opt_in"] is True
    assert status["gliner"]["available"] is False
    assert "transformers.js" in status["gliner"]["reason"]

    # Off by default (UMLS license question): the project must opt in.
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{pid}/options/synonyms",
        json={"terms": ["blood damage"], "candidates": ["haematologic injury"]},
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "sapbert_disabled"

    enabled = await _make_project(mapper_client)
    patched = await mapper_client.patch(
        f"/api/v1/mapper/projects/{enabled}", json={"settings": {"sapbert": True}}
    )
    assert patched.status_code == 200
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{enabled}/options/synonyms",
        json={"terms": ["blood damage"], "candidates": ["haematologic injury"], "threshold": 0.99},
    )
    # Without the model on disk this either serves (downloaded) or fails
    # closed with 503; the gate itself must be open.
    assert r.status_code in (200, 503)


async def test_availability_reports_download_state() -> None:
    out = entities.availability()
    assert set(out) == {"sapbert", "gliner"}
    assert out["gliner"] == {
        "available": False,
        "reason": entities.GLINER_REASON,
    }
