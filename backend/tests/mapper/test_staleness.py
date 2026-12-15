"""Staleness: snapshot comparison for the harvest and the map artifacts,
the degraded-routing lookup event, and the /jobs listing."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from journal_browser.models import MapperArtifact, MapperJob, MapperProject, MapperProjectEvent
from journal_browser.services.mapper import jobs, projects


@pytest.fixture
async def project(db) -> MapperProject:
    row = MapperProject(id="p-st", name="Staleness")
    db.add(row)
    await db.commit()
    return row


async def _artifact(db, project_id: str, kind: str, key: str, data: dict[str, Any]) -> None:
    db.add(MapperArtifact(project_id=project_id, kind=kind, key=key, data=data))
    await db.commit()


def test_input_hash_is_stable_and_order_sensitive_within_keys() -> None:
    assert projects.input_hash({"a": 1, "b": [1, 2]}) == projects.input_hash({"b": [1, 2], "a": 1})
    assert projects.input_hash({"a": 1}) != projects.input_hash({"a": 2})
    assert len(projects.input_hash("x")) == 16


def test_harvest_fresh_with_matching_snapshot(project) -> None:
    current = projects.query_inputs(project)
    summary = {
        "filter": current["filter"],
        "scope": current["scope"],
        "query_string": current["query_string"],
    }
    assert projects.harvest_staleness(project, summary) == {"stale": False, "reasons": []}
    assert projects.harvest_staleness(project, None) == {"stale": False, "reasons": []}


def test_harvest_stale_when_query_changes(project) -> None:
    current = projects.query_inputs(project)
    summary = {
        "filter": {**current["filter"], "title_and_abstract.search": "different"},
        "scope": current["scope"],
        "query_string": current["query_string"],
    }
    out = projects.harvest_staleness(project, summary)
    assert out == {"stale": True, "reasons": ["query_changed"]}


def test_harvest_stale_reports_settings_when_scope_changes(project) -> None:
    current = projects.query_inputs(project)
    project.settings = {"require_abstract": True}
    out = projects.harvest_staleness(
        project,
        {"filter": current["filter"], "scope": current["scope"]},
    )
    assert out == {"stale": True, "reasons": ["settings_changed"]}


def test_map_staleness_none_when_no_artifacts(project) -> None:
    assert projects.map_staleness(project, None, None) == {"stale": False, "reasons": []}


def test_map_staleness_on_spec_change(project) -> None:
    from journal_browser.services.mapper import mapspec

    spec = {"rows": [{"id": "r1"}]}
    project.map_spec = spec
    good = {"spec_hash": mapspec.spec_hash(spec)}
    stale = {"spec_hash": "deadbeef00000000"}
    assert projects.map_staleness(project, good, None) == {"stale": False, "reasons": []}
    assert projects.map_staleness(project, stale, None)["reasons"] == ["spec_changed"]


def test_map_staleness_when_harvest_is_newer_than_the_map(project) -> None:
    from journal_browser.services.mapper import mapspec

    spec = {"rows": [{"id": "r1"}]}
    project.map_spec = spec
    hash_ = mapspec.spec_hash(spec)
    old = datetime.now(UTC) - timedelta(hours=2)
    out = projects.map_staleness(
        project,
        {"spec_hash": hash_},
        {"generated_from": {"spec_hash": hash_}, "meta": {}},
        map_harvest_at=datetime.now(UTC),
        map_json_at=old,
    )
    assert out == {"stale": True, "reasons": ["harvest_newer"]}


def test_map_staleness_on_institution_change(project) -> None:
    from journal_browser.services.mapper import mapspec

    spec = {"rows": [{"id": "r1"}]}
    project.map_spec = spec
    project.institution_code = None
    map_json = {
        "generated_from": {"spec_hash": mapspec.spec_hash(spec)},
        "meta": {"institution": "utwente"},
    }
    out = projects.map_staleness(project, None, map_json)
    assert out == {"stale": True, "reasons": ["institution_changed"]}
    project.institution_code = "utwente"
    assert projects.map_staleness(project, None, map_json) == {"stale": False, "reasons": []}


async def test_concurrent_artifact_writes_upsert_one_row(db_engine, db, project) -> None:
    """Two jobs saving the same key at once used to race select-then-insert
    into a UniqueViolation; a rewrite must also move created_at."""
    maker = async_sessionmaker(db_engine, expire_on_commit=False)

    async def write(n: int) -> None:
        async with maker() as session:
            await projects.put_artifact(session, project.id, "map", "harvest", {"n": n})

    await asyncio.gather(write(1), write(2))
    rows = (await db.execute(select(MapperArtifact))).scalars().all()
    assert len(rows) == 1 and rows[0].data["n"] in (1, 2)
    first_at = rows[0].created_at

    await write(3)
    db.expire_all()
    row = (await db.execute(select(MapperArtifact))).scalar_one()
    assert row.data == {"n": 3} and row.created_at > first_at


async def test_staleness_endpoint_reports_fresh_results(mapper_client, db, project) -> None:
    await _artifact(
        db,
        project.id,
        "harvest",
        "run-1",
        {**projects.query_inputs(project), "total": 5},
    )
    response = await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/staleness")
    assert response.status_code == 200
    body = response.json()
    assert body["harvest"]["stale"] is False
    assert body["harvest"]["at"] is not None
    assert body["map"]["stale"] is False


async def test_staleness_endpoint_flags_changed_query(mapper_client, db, project) -> None:
    await _artifact(
        db,
        project.id,
        "harvest",
        "run-1",
        {**projects.query_inputs(project), "filter": {"old": "x"}, "query_string": "old"},
    )
    response = await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/staleness")
    assert response.status_code == 200
    body = response.json()["harvest"]
    assert body["stale"] is True
    assert body["reasons"] == ["query_changed"]
    assert body["at"] is not None


async def test_degraded_routing_event_within_window(db, project) -> None:
    db.add(
        MapperProjectEvent(
            project_id=project.id,
            kind="lookup_degraded",
            payload={"n": 3, "routing_error": "doi.org unreachable"},
        )
    )
    await db.commit()
    info = await projects.degraded_routing(db, project.id)
    assert info is not None and info["n"] == 3
    assert info["error"] == "doi.org unreachable"


async def test_degraded_routing_ignores_old_events(db, project) -> None:
    stale = MapperProjectEvent(
        project_id=project.id,
        kind="lookup_degraded",
        payload={"n": 1},
    )
    db.add(stale)
    await db.flush()
    stale.created_at = datetime.now(UTC) - timedelta(days=2)
    await db.commit()
    assert await projects.degraded_routing(db, project.id) is None


async def test_jobs_endpoint_lists_only_live_jobs(mapper_client, db, project) -> None:
    db.add(
        MapperJob(
            id="live-1",
            project_id=project.id,
            kind="harvest",
            status="running",
            progress={},
        )
    )
    db.add(
        MapperJob(
            id="done-1",
            project_id=project.id,
            kind="harvest",
            status="done",
            progress={},
        )
    )
    await db.commit()
    response = await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/jobs")
    assert response.status_code == 200
    rows = response.json()
    assert [row["id"] for row in rows] == ["live-1"]
    assert rows[0]["status"] == "running"


async def test_jobs_endpoint_empty_and_404(mapper_client, project) -> None:
    assert (await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/jobs")).json() == []
    assert (await mapper_client.get("/api/v1/mapper/projects/unknown/jobs")).status_code == 404


async def test_running_jobs_service_filters_by_project(db, project) -> None:
    db.add(MapperProject(id="p-other", name="Other"))
    await db.flush()
    db.add(MapperJob(id="other", project_id="p-other", kind="lookup", status="queued", progress={}))
    db.add(MapperJob(id="mine", project_id=project.id, kind="lookup", status="queued", progress={}))
    await db.commit()
    rows = await jobs.running_jobs(db, project.id)
    assert [row.id for row in rows] == ["mine"]
