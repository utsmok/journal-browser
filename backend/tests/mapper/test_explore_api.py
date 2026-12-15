"""Explorer HTTP surface: price preview, rounds breakdown, start-a-round,
and the explore view. Network fakes only; no live calls."""

import pytest

from journal_browser.config import reset_settings_cache
from journal_browser.models import MapperProjectPaper, MapperWork
from journal_browser.services.mapper import jobs, projects


@pytest.fixture
async def mapper_client(client, monkeypatch):
    monkeypatch.setenv("JB_ENABLE_MAPPER", "true")
    reset_settings_cache()
    yield client
    reset_settings_cache()


async def _make_project(client, name: str = "Explore api") -> dict:
    r = await client.post("/api/v1/mapper/projects", json={"name": name})
    assert r.status_code == 200, r.text
    return r.json()


async def test_explore_price_by_mode(mapper_client) -> None:
    project = await _make_project(mapper_client)
    base = f"/api/v1/mapper/projects/{project['id']}/explore/price"
    r = await mapper_client.post(base, json={"mode": "similar"})
    assert r.status_code == 200
    assert r.json()["calls"] == {} and r.json()["usd"] == 0.0
    r = await mapper_client.post(base, json={"mode": "query"})
    assert r.json()["calls"] == {"search": 1}
    r = await mapper_client.post(base, json={"mode": "all"})
    assert r.json()["calls"] == {"search": 1}  # no selection papers yet


async def test_explore_start_view_and_rounds(mapper_client, db) -> None:
    project = await _make_project(mapper_client)
    pid = project["id"]

    r = await mapper_client.get(f"/api/v1/mapper/projects/{pid}/explore/rounds")
    assert r.status_code == 200
    assert r.json() == {"rounds": []}

    r = await mapper_client.get(f"/api/v1/mapper/projects/{pid}/explore")
    assert r.status_code == 200
    assert r.json() == {
        "selection": [],
        "candidates": [],
        "edges": [],
        "rounds": [],
        "citing": [],
    }

    # One core paper, then start a local-only round (similar mode) as a job.
    work = MapperWork(
        canonical_id="c-api-core",
        openalex_id="W1",
        title="Core paper",
        tier="light",
        related_openalex_ids=["W300"],
    )
    db.add(work)
    await db.flush()
    db.add(MapperProjectPaper(project_id=pid, work_id=work.id, state="core", round=0))
    await db.commit()

    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{pid}/explore",
        json={"mode": "similar", "round": 1, "year_from": 2000, "types": ["article"]},
    )
    assert r.status_code == 202, r.text
    job_id = r.json()["job_id"]
    assert (await jobs._tasks[job_id].task) is not None
    db.expire_all()
    row = await jobs.get(db, job_id)
    assert row is not None and row.status == "done" and row.result is not None
    assert row.result["added"] == 0  # the fake-free path has no canon to resolve W300

    r = await mapper_client.post(f"/api/v1/mapper/projects/{pid}/explore", json={"mode": "bogus"})
    assert r.status_code == 422

    # The rounds endpoint mirrors the view's rounds (nothing included yet).
    view = await projects.papers(db, pid)
    assert view != []
    r = await mapper_client.get(f"/api/v1/mapper/projects/{pid}/explore/rounds")
    assert r.json() == {"rounds": []}
