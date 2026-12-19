"""The /api/v1/mapper HTTP surface, flag on and off."""

import base64
import json

import pytest

from journal_browser.config import reset_settings_cache
from journal_browser.models import MapperJob, MapperRequest, MapperWork


@pytest.fixture
async def mapper_client(client, monkeypatch):
    monkeypatch.setenv("JB_ENABLE_MAPPER", "true")
    reset_settings_cache()
    # Lookups must stay offline: no canon HTTP, no pooled OpenAlex client.
    from journal_browser.services.mapper import works

    async def _no_client(*a, **k):
        return None

    # The budget test needs the real openalex() back (its budget check
    # lives there); stash it before patching.
    client.real_openalex = works.mapper_clients.openalex
    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    monkeypatch.setattr(works, "make_canon", _offline_canon)
    yield client
    reset_settings_cache()


def _offline_canon(sources):
    from .helpers import FakeCanon

    return FakeCanon([])


async def _make_project(client, **overrides) -> dict:
    body = {"name": "mRNA vaccines", "brief": "Long-term safety"}
    body.update(overrides)
    r = await client.post("/api/v1/mapper/projects", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def test_flag_off_404(client) -> None:
    reset_settings_cache()
    assert (await client.get("/api/v1/mapper/status")).status_code == 404
    assert (await client.get("/api/v1/mapper/works/1")).status_code == 404
    assert (await client.get("/api/v1/mapper/export/skg-if")).status_code == 404


async def test_status_and_project_crud(mapper_client) -> None:
    c = mapper_client
    status = (await c.get("/api/v1/mapper/status")).json()
    assert status["enabled"] is True
    assert "openalex" in status["sources"]
    assert status["server_budget_usd"] == pytest.approx(0.10)

    project = await _make_project(c)
    assert project["name"] == "mRNA vaccines"
    assert project["brief"] == "Long-term safety"
    assert project["settings"] == {}
    pid = project["id"]

    # No list endpoint: project ids are capability URLs.
    assert (await c.get("/api/v1/mapper/projects")).status_code == 405

    updated = (
        await c.patch(
            f"/api/v1/mapper/projects/{pid}",
            json={"name": "mRNA safety", "settings": {"europepmc": True}},
        )
    ).json()
    assert updated["name"] == "mRNA safety"
    assert updated["settings"] == {"europepmc": True}

    assert (await c.get("/api/v1/mapper/projects/nope")).status_code == 404


async def test_papers_put_and_event_log(mapper_client, db) -> None:
    c = mapper_client
    pid = (await _make_project(c))["id"]
    work = MapperWork(canonical_id="c-p", doi="10.1234/paper", title="P", tier="light")
    db.add(work)
    await db.commit()

    put = await c.put(
        f"/api/v1/mapper/projects/{pid}/papers/{work.id}",
        json={"state": "core", "note": "key paper", "round": 2},
    )
    assert put.status_code == 200, put.text
    paper = put.json()
    assert paper["state"] == "core"
    assert paper["work_id"] == work.id
    assert paper["work"]["doi"] == "10.1234/paper"
    assert paper["round"] == 2

    events = (await c.get(f"/api/v1/mapper/projects/{pid}/events")).json()
    assert any(e["kind"] == "state" and e["payload"]["work_id"] == work.id for e in events)

    papers = (await c.get(f"/api/v1/mapper/projects/{pid}/papers")).json()
    assert [p["work_id"] for p in papers] == [work.id]
    assert papers[0]["state"] == "core"

    # Unknown work id: 404.
    assert (
        await c.put(f"/api/v1/mapper/projects/{pid}/papers/999999", json={"state": "core"})
    ).status_code == 404


async def test_jobs_endpoints(mapper_client, db) -> None:
    c = mapper_client
    pid = (await _make_project(c))["id"]
    job = MapperJob(
        id="job0123456789ffffffffffff",
        project_id=pid,
        kind="works-lookup",
        status="running",
        progress={"total": 30},
    )
    db.add(job)
    await db.commit()

    got = (await c.get(f"/api/v1/mapper/projects/{pid}/jobs/{job.id}")).json()
    assert got["id"] == job.id
    assert got["status"] == "running"
    assert got["kind"] == "works-lookup"
    assert got["progress"] == {"total": 30}

    assert (
        await c.get(f"/api/v1/mapper/projects/{pid}/jobs/00000000-0000-0000-0000-000000000000")
    ).status_code == 404

    # No live task in this process: the cancel endpoint answers with the row.
    cancel = await c.post(f"/api/v1/mapper/projects/{pid}/jobs/{job.id}/cancel")
    assert cancel.status_code == 200
    assert cancel.json()["id"] == job.id


async def test_usage_shape_and_spent(mapper_client, db) -> None:
    c = mapper_client
    pid = (await _make_project(c))["id"]
    db.add_all(
        [
            MapperRequest(
                project_id=pid,
                source="openalex",
                endpoint="/works",
                credential="server",
                call_class="filter",
                cost_usd=0.0001,
            ),
            MapperRequest(
                project_id=pid,
                source="openalex",
                endpoint="/works",
                credential="server",
                call_class="search",
                cost_usd=0.001,
                cache_hit=True,
            ),
            MapperRequest(
                project_id=pid,
                source="openalex",
                endpoint="/works",
                credential="user",
                call_class="search",
                cost_usd=0.001,
            ),
        ]
    )
    await db.commit()
    usage = (await c.get(f"/api/v1/mapper/projects/{pid}/usage")).json()
    assert usage["cost_today"] == pytest.approx(0.0021)
    assert usage["cache_hits_today"] == 1
    assert usage["server_budget_usd"] == pytest.approx(0.10)
    assert usage["server_spent_today"] == pytest.approx(0.0011)  # user key costs excluded
    assert usage["server_remaining_usd"] is None  # no server key configured
    assert usage["openalex_daily_remaining_usd"] is None  # no user key header sent
    assert {(r["source"], r["call_class"], r["calls"]) for r in usage["rows"]} == {
        ("openalex", "filter", 1),
        ("openalex", "search", 2),
    }


async def test_work_endpoint_shape(mapper_client, db) -> None:
    c = mapper_client
    work = MapperWork(
        canonical_id="c-w",
        doi="10.1234/w",
        openalex_id="W1234567890",
        title="W",
        year=2023,
        tier="full",
        cited_by={"openalex": 5},
        referenced_openalex_ids=["W999000001"],
        per_source={"openalex": {"cited_by": 5}},
        sources=["openalex", "crossref"],
    )
    db.add(work)
    await db.commit()
    got = (await c.get(f"/api/v1/mapper/works/{work.id}")).json()
    assert got["doi"] == "10.1234/w"
    assert got["openalex_id"] == "W1234567890"
    assert got["cited_by"]["openalex"] == 5
    assert got["referenced_openalex_ids"] == ["W999000001"]
    assert got["tier"] == "full"
    assert (await c.get("/api/v1/mapper/works/99999999")).status_code == 404


async def test_lookup_sync_under_limit(mapper_client) -> None:
    import unittest.mock

    from journal_browser.services.mapper import works

    from .helpers import FakeCanon, fused_work

    fake = FakeCanon([fused_work()])

    async def _no_client(*a, **k):
        return None

    pid = (await _make_project(mapper_client))["id"]

    with (
        unittest.mock.patch.object(works, "make_canon", lambda sources, **k: fake),
        unittest.mock.patch.object(works.mapper_clients, "openalex", _no_client),
    ):
        resp = await mapper_client.post(
            f"/api/v1/mapper/projects/{pid}/works/lookup",
            json={"ids": ["10.1234/mapper-test"], "tier": "light"},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["works"]["10.1234/mapper-test"] > 0
    assert fake.asked


async def test_lookup_over_limit_becomes_job(mapper_client) -> None:
    pid = (await _make_project(mapper_client))["id"]
    resp = await mapper_client.post(
        f"/api/v1/mapper/projects/{pid}/works/lookup",
        json={"ids": [f"10.1234/{i:04x}" for i in range(26)]},
    )
    assert resp.status_code == 202, resp.text
    assert resp.json()["job_id"]


async def test_budget_exceeded_402(mapper_client, monkeypatch) -> None:
    from journal_browser.services.mapper import costs, works

    monkeypatch.setenv("JB_OPENALEX_API_KEY", "srv-test-key")
    reset_settings_cache()

    async def rich(*a, **k):
        return 1.0

    monkeypatch.setattr(costs, "spent_today", rich)
    # The fixture patched the pooled client away; the budget check lives
    # in the real openalex(), so restore it for this test.
    monkeypatch.setattr(works.mapper_clients, "openalex", mapper_client.real_openalex)
    pid = (await _make_project(mapper_client))["id"]
    resp = await mapper_client.post(
        f"/api/v1/mapper/projects/{pid}/works/lookup",
        json={"ids": ["10.1234/unknown-budget"]},
    )
    assert resp.status_code == 402, resp.text
    assert resp.json()["detail"] == "openalex_budget"


async def test_keys_check_without_header(mapper_client) -> None:
    r = await mapper_client.post("/api/v1/mapper/keys/check")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sources"] == {}
    assert body["budget"]["server_budget_usd"] == pytest.approx(0.10)
    assert body["budget"]["server_remaining_usd"] is None  # no server key


async def test_keys_check_with_user_key(mapper_client, monkeypatch) -> None:
    from journal_browser.services.mapper import clients, context

    class Limit:
        def __init__(self, remaining):
            self.daily_remaining_usd = remaining

    class Rate:
        def __init__(self, remaining):
            self.rate_limit = Limit(remaining)

    answer = {"remaining": 0.42}

    class FakeOA:
        async def rate_limit(self):
            return Rate(answer["remaining"])

    seen_keys = []

    async def fake_openalex(*, check_budget=True):
        # The real getter picks its credential from this contextvar.
        seen_keys.append(context.current_keys.get().openalex)
        return FakeOA()

    monkeypatch.setattr(clients, "openalex", fake_openalex)
    header = base64.b64encode(json.dumps({"openalex": "user-key"}).encode()).decode()
    r = await mapper_client.post(
        "/api/v1/mapper/keys/check",
        headers={"X-Mapper-Keys": header},
    )
    assert r.status_code == 200, r.text
    assert r.json()["sources"]["openalex"] is True
    assert seen_keys == ["user-key"]

    # OpenAlex answers an unknown key as a keyless caller: no daily budget.
    answer["remaining"] = None
    r = await mapper_client.post(
        "/api/v1/mapper/keys/check",
        headers={"X-Mapper-Keys": header},
    )
    assert r.json()["sources"]["openalex"] is False


async def test_export_skg_if_missing_and_present(mapper_client, tmp_path, monkeypatch) -> None:
    from datetime import UTC, datetime

    from bibliocanon.adapters.work.openalex import to_record as openalex_to_record
    from bibliocanon.export import SKG_IF_CONTEXT
    from bibliocanon.store import Store

    from journal_browser.services.mapper import works as mapper_works

    from .helpers import oa_work

    landing = tmp_path / "landing"
    monkeypatch.setenv("JB_LANDING_DIR", str(landing))
    reset_settings_cache()
    monkeypatch.setattr(mapper_works, "_store", None)

    canon_file = landing / "mapper" / "canon.sqlite"
    r = await mapper_client.get("/api/v1/mapper/export/skg-if")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/ld+json")
    assert r.headers["content-disposition"] == 'attachment; filename="mapper_works.skg-if.json"'
    assert r.json() == {"@context": SKG_IF_CONTEXT, "@graph": []}
    assert not canon_file.exists()

    canon_file.parent.mkdir(parents=True, exist_ok=True)
    store = Store(canon_file)
    store.add_records([openalex_to_record(oa_work(), fetched_at=datetime.now(UTC))])
    store.commit()
    monkeypatch.setattr(mapper_works, "_store", None)

    r1 = await mapper_client.get("/api/v1/mapper/export/skg-if")
    assert r1.status_code == 200
    assert r1.headers["content-type"].startswith("application/ld+json")
    assert r1.headers["content-disposition"] == 'attachment; filename="mapper_works.skg-if.json"'
    body = r1.json()
    assert body["@context"] == SKG_IF_CONTEXT
    assert len(body["@graph"]) == 1
    assert body["@graph"][0]["entity_type"] == "product"
    assert (landing / "mapper" / "canon.skg-if.json").exists()

    # Second call reuses the cached file cleanly.
    r2 = await mapper_client.get("/api/v1/mapper/export/skg-if")
    assert r2.status_code == 200
    assert r2.json() == body
