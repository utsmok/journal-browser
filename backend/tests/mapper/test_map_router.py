"""Map-stage routes: validation, view, jobs, overrides, export."""

import csv
import io
import secrets
from typing import Any

from journal_browser.models import MapperProject
from journal_browser.services.mapper import clients, jobs, mapbuild, projects, works

from .helpers import oa_work

SPEC: dict[str, Any] = {
    "rows": [
        {"id": "silico", "label": "In silico", "abstraction": "in silico", "query": "modeling"},
        {"id": "vitro", "label": "In vitro", "abstraction": "in vitro", "query": "bench"},
    ],
    "columns": [
        {"id": "lvad", "label": "LVAD", "kind": "device", "query": "lvad"},
        {"id": "heart", "label": "Heart", "kind": "organ", "query": "heart"},
    ],
    "probes": [{"id": "p1", "label": "Blood pump", "query": "lvad", "statement": "no validation"}],
}

BREAKING: dict[str, Any] = {"rows": [{"id": "BAD ID", "label": "", "query": "x"}]}


async def _project(db, **kw: Any) -> MapperProject:
    kw.setdefault("id", secrets.token_hex(16))
    row = MapperProject(name="Map route", **kw)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


class _FakeWorks:
    def __init__(self, titles: list[str]) -> None:
        self._works = [
            oa_work(id=f"W{i:09d}", title=title) for i, title in enumerate(titles, start=1)
        ]

    async def search(self, filters: dict[str, str], **_: Any):
        clause = filters.get("title_and_abstract.search", "").lower()
        words = clause.replace('"', " ").replace("(", " ").replace(")", " ").split()
        matched = [w for w in self._works if any(word in (w.title or "").lower() for word in words)]
        return type("P", (), {"results": matched, "total": len(matched)})()

    async def group_by(self, field: str, filters: dict[str, str] | None = None):
        return type("P", (), {"results": [], "total": 0})()

    async def count(self, filters: dict[str, str]) -> int:
        return 0


async def test_validate_endpoint(mapper_client) -> None:
    c = mapper_client
    bad = await c.post("/api/v1/mapper/projects/x/map/spec/validate", json={"spec": BREAKING})
    assert bad.status_code == 200
    assert bad.json()["errors"]
    good = await c.post("/api/v1/mapper/projects/x/map/spec/validate", json={"spec": SPEC})
    assert good.json() == {"errors": []}


async def test_view_empty_project(mapper_client, db) -> None:
    project = await _project(db)
    out = (await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/map")).json()
    assert out["spec"] == {"rows": [], "columns": [], "probes": []}
    assert out["harvest"] is None
    assert out["map"] is None
    assert out["overrides"] == {}
    assert out["price"]["calls"]["search"] == 0


async def test_harvest_job_flow(mapper_client, db, monkeypatch) -> None:
    project = await _project(db, map_spec=SPEC)

    async def _openalex(*a: Any, **k: Any):
        return type("C", (), {"works": _FakeWorks(["lvad modeling", "bench heart"])})()

    monkeypatch.setattr(clients, "openalex", _openalex)
    started = await mapper_client.post(f"/api/v1/mapper/projects/{project.id}/map/harvest")
    assert started.status_code == 202
    job_id = started.json()["job_id"]
    await jobs._tasks[job_id].task
    poll = await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/jobs/{job_id}")
    assert poll.json()["status"] == "done"

    out = (await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/map")).json()
    assert out["harvest"]["cells"] == 4
    assert out["harvest"]["works"] == 2
    assert out["harvest"]["specChanged"] is False


async def test_harvest_rejects_broken_spec(mapper_client, db) -> None:
    project = await _project(db, map_spec=BREAKING)
    started = await mapper_client.post(f"/api/v1/mapper/projects/{project.id}/map/harvest")
    assert started.status_code == 400
    assert started.json()["detail"]["errors"]


async def test_build_requires_fresh_harvest(mapper_client, db, monkeypatch) -> None:
    project = await _project(db, map_spec=SPEC)
    missing = await mapper_client.post(f"/api/v1/mapper/projects/{project.id}/map/build")
    assert missing.status_code == 400

    async def _openalex(*a: Any, **k: Any):
        return _FakeWorks(["lvad modeling"])

    monkeypatch.setattr(clients, "openalex", _openalex)
    await mapper_client.post(f"/api/v1/mapper/projects/{project.id}/map/harvest")

    # Change the spec behind the harvest's back: stale -> 400.
    stale = await mapper_client.post(f"/api/v1/mapper/projects/{project.id}/map/build")
    assert stale.status_code == 400


async def test_overrides_roundtrip(mapper_client, db) -> None:
    project = await _project(db)
    saved = await mapper_client.put(
        f"/api/v1/mapper/projects/{project.id}/map/overrides",
        json={"overrides": {"silico|lvad": {"dismissed": True}}},
    )
    assert saved.status_code == 200
    out = (await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/map")).json()
    assert out["overrides"] == {"silico|lvad": {"dismissed": True}}


async def test_curation_roundtrip(mapper_client, db) -> None:
    project = await _project(db, settings={"europepmc": True})
    saved = await mapper_client.put(
        f"/api/v1/mapper/projects/{project.id}/map/curation",
        json={"curation": {"clusters": {"3": {"label": "Blood pumps", "hidden": True}}}},
    )
    assert saved.status_code == 200
    out = (await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/map")).json()
    assert out["curation"]["clusters"]["3"]["label"] == "Blood pumps"

    # A second PUT replaces only the sections it sends and keeps the rest.
    second = await mapper_client.put(
        f"/api/v1/mapper/projects/{project.id}/map/curation",
        json={"curation": {"works": {"12": {"starred": True}}}},
    )
    assert second.status_code == 200
    row = await db.get(MapperProject, project.id)
    assert row is not None
    await db.refresh(row)  # the test session cached the pre-PUT row
    assert row.settings["europepmc"] is True
    assert row.settings["curation"]["works"]["12"]["starred"] is True
    assert row.settings["curation"]["clusters"]["3"]["hidden"] is True

    events = (await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/events")).json()
    assert "map_curation" in [event["kind"] for event in events]


async def test_export_csv_and_json(mapper_client, db, monkeypatch) -> None:
    project = await _project(db, map_spec=SPEC)

    async def _openalex(*a: Any, **k: Any):
        return type("C", (), {"works": _FakeWorks(["lvad modeling", "bench heart"])})()

    monkeypatch.setattr(clients, "openalex", _openalex)
    started = await mapper_client.post(f"/api/v1/mapper/projects/{project.id}/map/harvest")
    await jobs._tasks[started.json()["job_id"]].task

    async def fake_embed(texts: list[str]) -> list[list[float]]:
        return [[float(len(text) % 5)] + [0.0] * 383 for text in texts]

    monkeypatch.setattr(works, "embed_texts", fake_embed)
    monkeypatch.setattr(mapbuild, "_rerank_fn", lambda: None)

    async def _no_europepmc(*a: Any, **k: Any):
        raise RuntimeError("offline")

    monkeypatch.setattr(clients, "europepmc", _no_europepmc)
    build = await mapper_client.post(f"/api/v1/mapper/projects/{project.id}/map/build")
    assert build.status_code == 202
    await jobs._tasks[build.json()["job_id"]].task

    missing = await mapper_client.get("/api/v1/mapper/projects/x/map/export")
    assert missing.status_code == 404

    csv_out = await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/map/export?format=csv")
    assert csv_out.status_code == 200
    assert "text/csv" in csv_out.headers["content-type"]
    lines = csv_out.text.strip().splitlines()
    assert len(lines) == 5  # header + 2x2 cells
    assert "row,row label,column,column label" in lines[0]
    assert "silico,In silico,lvad,LVAD" in lines[1]

    json_out = await mapper_client.get(
        f"/api/v1/mapper/projects/{project.id}/map/export?format=json"
    )
    assert "application/json" in json_out.headers["content-type"]
    assert json_out.json()["meta"]["brief"] == ""  # no brief on this project

    bad = await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/map/export?format=xls")
    assert bad.status_code == 400


async def test_export_csv_neutralizes_formula_cells(mapper_client, db) -> None:
    project = await _project(db)
    formula_spec = {
        "rows": [
            {"id": "r1", "label": "=1+1", "abstraction": "in silico", "query": "a"},
            {"id": "r2", "label": "-SUM(1,1)", "abstraction": "in vitro", "query": "b"},
            {"id": "r3", "label": "-42", "abstraction": "in vivo", "query": "c"},
        ],
        "columns": [
            {"id": "c1", "label": "+2+2", "kind": "device", "query": "x"},
            {"id": "c2", "label": "@cmd", "kind": "organ", "query": "y"},
        ],
        "probes": [],
    }
    patched = await mapper_client.patch(
        f"/api/v1/mapper/projects/{project.id}",
        json={"map_spec": formula_spec},
    )
    assert patched.status_code == 200

    await projects.put_artifact(
        db,
        project.id,
        "map",
        "map.json",
        {
            "cells": [
                {
                    "m": "r1",
                    "t": "c1",
                    "total": 10,
                    "inst": 2,
                    "expected": 1.5,
                    "verdict": "=HYPERLINK()",
                    "gap": True,
                    "modifier": -1.5,
                },
                {
                    "m": "r3",
                    "t": "c2",
                    "total": 5,
                    "inst": 0,
                    "expected": 0.5,
                    "verdict": "ok",
                    "gap": False,
                    "modifier": -5,
                },
            ]
        },
    )

    resp = await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/map/export?format=csv")
    assert resp.status_code == 200
    rows = list(csv.reader(io.StringIO(resp.text)))
    assert len(rows) == 7  # header + 3x2 cells
    by_pair = {(r[0], r[2]): r for r in rows[1:]}

    # Formula-leading labels and cell fields are prefixed with an apostrophe.
    assert by_pair[("r1", "c1")][1] == "'=1+1"
    assert by_pair[("r1", "c1")][3] == "'+2+2"
    assert by_pair[("r1", "c1")][7] == "'=HYPERLINK()"
    assert by_pair[("r2", "c2")][1] == "'-SUM(1,1)"
    assert by_pair[("r2", "c2")][3] == "'@cmd"

    # Plain negative numbers remain unprefixed.
    assert by_pair[("r1", "c1")][9] == "-1.5"
    assert by_pair[("r3", "c2")][1] == "-42"
    assert by_pair[("r3", "c2")][9] == "-5"


async def test_job_event_logged(mapper_client, db, monkeypatch) -> None:
    project = await _project(db, map_spec=SPEC)

    async def _openalex(*a: Any, **k: Any):
        return type("C", (), {"works": _FakeWorks(["lvad"])})()

    monkeypatch.setattr(clients, "openalex", _openalex)
    started = await mapper_client.post(f"/api/v1/mapper/projects/{project.id}/map/harvest")
    await jobs._tasks[started.json()["job_id"]].task
    saved = await mapper_client.put(
        f"/api/v1/mapper/projects/{project.id}/map/overrides",
        json={"overrides": {}},
    )
    assert saved.status_code == 200
    events = (await mapper_client.get(f"/api/v1/mapper/projects/{project.id}/events")).json()
    kinds = [event["kind"] for event in events]
    assert "map_harvest" in kinds and "map_overrides" in kinds
