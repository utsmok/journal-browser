"""Screening stage: queue items, labels and their state implications."""

import pytest
from sqlalchemy import inspect

from journal_browser.config import reset_settings_cache
from journal_browser.models import MapperCitationEdge, MapperProjectPaper, MapperWork
from journal_browser.services.mapper import projects


@pytest.fixture
async def mapper_client(client, monkeypatch):
    monkeypatch.setenv("JB_ENABLE_MAPPER", "true")
    reset_settings_cache()
    yield client
    reset_settings_cache()


async def _make_project(client) -> str:
    r = await client.post("/api/v1/mapper/projects", json={"name": "screening probe"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


async def test_items_order_and_cited_core(mapper_client, db) -> None:
    pid = await _make_project(mapper_client)
    core = MapperWork(
        canonical_id="c-core", doi="10.1234/core", title="Core seed paper", tier="light"
    )
    candidate = MapperWork(
        canonical_id="c-cand",
        doi="10.1234/cand",
        title="A candidate about organ-on-chip",
        abstract="Mock loop perfusion",
        year=2023,
        tier="light",
    )
    other = MapperWork(canonical_id="c-other", doi="10.1234/other", title="Unrelated", tier="light")
    db.add_all([core, candidate, other])
    await db.commit()
    db.add_all(
        [
            MapperProjectPaper(project_id=pid, work_id=core.id, state="core"),
            MapperProjectPaper(project_id=pid, work_id=candidate.id, state="candidate"),
            MapperProjectPaper(project_id=pid, work_id=other.id, state="candidate"),
        ]
    )
    # The candidate cites the core paper; the other candidate does not.
    db.add(
        MapperCitationEdge(
            citing_id=candidate.id, cited_id=core.id, source="openalex", from_reference_list=True
        )
    )
    await db.commit()

    r = await mapper_client.get(f"/api/v1/mapper/projects/{pid}/screening/items")
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    # Candidates first, in work-id order; the core seed comes last.
    assert [item["state"] for item in items] == ["candidate", "candidate", "core"]
    by_title = {item["title"]: item for item in items}
    cand = by_title["A candidate about organ-on-chip"]
    assert cand["cited_core"] == 1
    assert cand["abstract"] == "Mock loop perfusion"
    assert cand["doi"] == "10.1234/cand"
    assert by_title["Core seed paper"]["cited_core"] == 0


async def test_label_sets_state_and_reason_and_undo(mapper_client, db) -> None:
    pid = await _make_project(mapper_client)
    work = MapperWork(canonical_id="c-1", doi="10.1234/one", title="One", tier="light")
    db.add(work)
    await db.commit()
    db.add(MapperProjectPaper(project_id=pid, work_id=work.id, state="candidate"))
    await db.commit()
    base = f"/api/v1/mapper/projects/{pid}/screening/label"

    include = await mapper_client.post(base, json={"work_id": work.id, "label": "relevant"})
    assert include.status_code == 200, include.text
    paper = include.json()
    assert paper["state"] == "included"
    assert paper["screening_label"] == "relevant"
    assert any(entry["via"] == "screening" for entry in paper["provenance"])

    exclude = await mapper_client.post(
        base, json={"work_id": work.id, "label": "irrelevant", "reason": "Wrong population"}
    )
    assert exclude.status_code == 200, exclude.text
    paper = exclude.json()
    assert paper["state"] == "excluded"
    assert paper["screening_label"] == "irrelevant"
    assert paper["note"] == "Wrong population"

    undo = await mapper_client.post(base, json={"work_id": work.id, "label": None})
    assert undo.status_code == 200, undo.text
    paper = undo.json()
    assert paper["state"] == "candidate"
    assert paper["screening_label"] is None

    events = (await mapper_client.get(f"/api/v1/mapper/projects/{pid}/events")).json()
    screening_events = [e for e in events if e["kind"] == "screening"]
    # Newest first.
    assert [e["payload"]["label"] for e in screening_events] == [
        None,
        "irrelevant",
        "relevant",
    ]
    assert screening_events[1]["payload"]["reason"] == "Wrong population"

    items = (await mapper_client.get(f"/api/v1/mapper/projects/{pid}/screening/items")).json()[
        "items"
    ]
    assert items[0]["screening_label"] is None


async def test_label_unknown_paper_404(mapper_client, db) -> None:
    pid = await _make_project(mapper_client)
    work = MapperWork(canonical_id="c-2", doi="10.1234/two", title="Two", tier="light")
    db.add(work)
    await db.commit()
    # No paper row for this work in this project.
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{pid}/screening/label",
        json={"work_id": work.id, "label": "relevant"},
    )
    assert r.status_code == 404


async def test_paper_lists_defer_columns_and_a_later_load_fills_them(mapper_client, db) -> None:
    pid = await _make_project(mapper_client)
    work = MapperWork(canonical_id="c-vec", title="t", tier="light", embedding=[0.5] * 384)
    db.add(work)
    await db.commit()
    db.add(MapperProjectPaper(project_id=pid, work_id=work.id, state="core"))
    await db.commit()
    db.expunge_all()

    [(_, row)] = await projects.papers(db, pid)
    assert {"embedding", "embedding_text_hash", "per_source"} <= inspect(row).unloaded

    # The ranking reads the vector after the same session listed the papers.
    [(_, again)] = await projects.papers(db, pid, with_embedding=True)
    assert again is row
    assert list(row.embedding) == [0.5] * 384
