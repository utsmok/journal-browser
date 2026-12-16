"""Search workspace service: ranking, reasons, results schema, bulk
states, expand, inputs hash, and the run job with faked network."""

import math
import types
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select

from journal_browser.models import (
    MapperCitationEdge,
    MapperExpansion,
    MapperProject,
    MapperProjectEvent,
    MapperProjectPaper,
    MapperWork,
)
from journal_browser.routers.mapper import schemas
from journal_browser.services.mapper import clients as mapper_clients
from journal_browser.services.mapper import jobs, projects
from journal_browser.services.mapper import search as search_service

from .helpers import oa_work


@pytest.fixture(autouse=True)
def _fake_embeddings(monkeypatch):
    """Deterministic 384-dim vectors: every text embeds to the same
    unit direction, so similarity is assertable (all cosines 1.0)."""

    async def fake_embed(texts):
        return [[0.25] * 384 for _ in texts]

    monkeypatch.setattr(search_service.works, "embed_texts", fake_embed)


async def _project(db, settings: dict | None = None) -> MapperProject:
    project = MapperProject(id="p-search", name="Search", settings=settings or {})
    db.add(project)
    await db.commit()
    return project


async def _graph(db, pid: str) -> dict[str, MapperWork]:
    """A small synthetic project: one core and one kept seed, a candidate
    that cites both seeds (reference list + stored edge), a weak keyword
    hit, a related-work hit, and an excluded paper with no hits."""
    core = MapperWork(
        canonical_id="c1",
        doi="10.1234/s1",
        openalex_id="W1",
        title="Seed one alpha",
        tier="full",
        referenced_openalex_ids=["W90"],
        embedding=[0.25] * 384,
    )
    included = MapperWork(
        canonical_id="c2",
        doi="10.1234/s2",
        openalex_id="W2",
        title="Seed two beta",
        tier="full",
        related_openalex_ids=["W6"],
        embedding=[0.25] * 384,
    )
    cand = MapperWork(
        canonical_id="c3",
        doi="10.1234/c1",
        openalex_id="W3",
        title="Candidate gamma",
        tier="full",
        referenced_openalex_ids=["W90", "W1"],
        embedding=[0.25] * 384,
    )
    weak = MapperWork(
        canonical_id="c4",
        doi="10.1234/c2",
        openalex_id="W4",
        title="Weak delta",
        tier="full",
        referenced_openalex_ids=["W91"],
        embedding=[0.25] * 384,
    )
    related = MapperWork(
        canonical_id="c5",
        doi="10.1234/r1",
        openalex_id="W6",
        title="Related epsilon",
        tier="full",
        embedding=[0.25] * 384,
    )
    excluded = MapperWork(
        canonical_id="c6",
        doi="10.1234/x1",
        openalex_id="W5",
        title="Excluded zeta",
        tier="full",
        embedding=[0.25] * 384,
    )
    db.add_all([core, included, cand, weak, related, excluded])
    await db.flush()
    for work, state in (
        (core, "core"),
        (included, "included"),
        (cand, "candidate"),
        (weak, "candidate"),
        (related, "candidate"),
        (excluded, "excluded"),
    ):
        db.add(MapperProjectPaper(project_id=pid, work_id=work.id, state=state, round=0))
    # The candidate also cites the kept seed through a stored edge.
    db.add(MapperCitationEdge(citing_id=cand.id, cited_id=included.id, source="opencitations"))
    await db.commit()
    return {
        "core": core,
        "included": included,
        "cand": cand,
        "weak": weak,
        "related": related,
        "excluded": excluded,
    }


async def _put_artifact(db, pid: str, extra: dict | None = None) -> None:
    data = {
        "inputs_hash": "hash0",
        "lists": {"keyword": [], "semantic": []},
        "per_method": {m: {"found": 0, "note": None} for m in search_service.SEARCH_METHODS},
        "usd": 0.012,
        "previous_top50": [],
        "top50": [],
        "layout": {},
        "clusters": [],
    }
    data.update(extra or {})
    await projects.put_artifact(db, pid, "search", "run", data)


async def test_ranking_reasons_and_schema(db) -> None:
    project = await _project(db)
    works = await _graph(db, project.id)

    await _put_artifact(
        db,
        project.id,
        {
            "lists": {"keyword": [works["cand"].id, works["weak"].id], "semantic": []},
            "per_method": {
                **{m: {"found": 0, "note": None} for m in search_service.SEARCH_METHODS},
                "keyword": {"found": 2, "note": None},
            },
        },
    )

    data = await search_service.results(db, project)
    # The full response validates against the contract schema.
    schemas.ResultsOut(**data)

    order = [row["work_id"] for row in data["results"]]
    # The candidate leads (two seed links, keyword rank 1, cocitation,
    # coupling); the core seed follows (cited by the candidate, shares a
    # reference, similarity), then the weak keyword hit, the kept seed
    # (cited in list), the related hit, and the untouched exclusion.
    assert order == [
        works["cand"].id,
        works["core"].id,
        works["weak"].id,
        works["included"].id,
        works["related"].id,
        works["excluded"].id,
    ]

    rows = {row["work_id"]: row for row in data["results"]}
    cand = rows[works["cand"].id]
    # Cites both seeds (reference list + edge), ranks first in keyword.
    assert cand["signals"]["cites_seeds"] == 2
    assert cand["signals"]["cited_by_seeds"] == 0
    assert cand["signals"]["keyword_rank"] == 1
    # Salton against the virtual seed paper: shared {W90} plus the edge
    # to the kept seed = 2, |refs| = 3, |virtual refs| = 1.
    assert cand["signals"]["cocitation"] == pytest.approx(2 / math.sqrt(3), abs=1e-3)
    # Adamic/Adar over {W90}, named by 2 universe works.
    assert cand["signals"]["coupling"] == pytest.approx(1.0 / math.log(3.0), abs=1e-3)
    assert cand["signals"]["similarity"] == pytest.approx(1.0, abs=1e-3)
    assert cand["methods"] == ["keyword", "citing"]
    assert [(v["method"], v["from_work_id"]) for v in cand["via"]] == [
        ("keyword", None),
        ("citing", works["included"].id),
    ]
    assert cand["via"][0]["rank"] == 1 and cand["via"][1]["rank"] is None
    reason_kinds = [reason["kind"] for reason in cand["reasons"]]
    assert reason_kinds[0] == "cites_seeds"
    seed_reason = cand["reasons"][0]
    assert seed_reason["value"] == 2 and seed_reason["of"] == 2
    assert "keyword_rank" in reason_kinds

    related = rows[works["related"].id]
    assert related["methods"] == ["related"]
    assert "related" in [reason["kind"] for reason in related["reasons"]]

    # Every state shows up; the excluded paper without hits sits last.
    assert rows[works["excluded"].id]["state"] == "excluded"
    assert rows[works["core"].id]["state"] == "core"

    # Stored edge plus the reference-list link, both within the top 300.
    assert data["edges"] == [
        [works["cand"].id, works["core"].id],
        [works["cand"].id, works["included"].id],
    ]

    assert data["counts"] == {"seeds": 1, "kept": 1, "excluded": 1, "candidates": 3}
    assert data["run"]["status"] == "idle"
    assert data["run"]["usd"] == 0.012
    assert data["suggestions"]["seeds"] == [works["cand"].id]
    assert data["suggestions"]["saturation"] == {"new_in_top50": 6, "has_previous": False}


async def test_results_without_run(db) -> None:
    project = await _project(db)
    works = await _graph(db, project.id)
    data = await search_service.results(db, project)
    schemas.ResultsOut(**data)
    assert data["run"]["status"] == "idle"
    assert data["run"]["inputs_changed"] is False
    assert all(method["enabled"] for method in data["run"]["methods"])
    # With no run the stored graph still ranks: the stored edge makes the
    # candidate a citing hit, the related list makes the related work a
    # hit; only the weak candidate without any link stays out.
    assert len(data["results"]) == 5
    assert [row["work_id"] for row in data["results"]] == [
        works["cand"].id,
        works["core"].id,
        works["included"].id,
        works["related"].id,
        works["excluded"].id,
    ]


async def test_inputs_changed_flips_with_brief(db) -> None:
    project = await _project(db)
    works = await _graph(db, project.id)
    s_ids = [works["core"].id, works["included"].id]
    await _put_artifact(
        db,
        project.id,
        {"inputs_hash": search_service._inputs_hash(project, s_ids, [works["excluded"].id])},
    )
    data = await search_service.results(db, project)
    assert data["run"]["inputs_changed"] is False

    project.brief = "a different research question"
    await db.commit()
    data = await search_service.results(db, project)
    assert data["run"]["inputs_changed"] is True


async def test_set_states_bulk(db) -> None:
    project = await _project(db)
    works = await _graph(db, project.id)

    updated = await search_service.set_states(
        db, project.id, [works["cand"].id, works["weak"].id], "excluded"
    )
    assert updated == 2
    rows = (await db.execute(select(MapperProjectPaper))).scalars().all()
    by_work = {row.work_id: row for row in rows}
    assert by_work[works["cand"].id].state == "excluded"
    assert by_work[works["weak"].id].state == "excluded"
    # Existing papers keep their provenance; the event log has the batch.
    assert by_work[works["cand"].id].round == 0
    events = (await db.execute(select(MapperProjectEvent))).scalars().all()
    assert any(
        event.kind == "state" and event.payload.get("state") == "excluded" for event in events
    )

    # A paper row that does not exist yet is inserted.
    fresh = MapperWork(canonical_id="c-new", openalex_id="W9", title="Fresh eta", tier="full")
    db.add(fresh)
    await db.commit()
    updated = await search_service.set_states(db, project.id, [fresh.id], "included")
    assert updated == 1
    rows = (
        (await db.execute(select(MapperProjectPaper).where(MapperProjectPaper.work_id == fresh.id)))
        .scalars()
        .all()
    )
    assert len(rows) == 1 and rows[0].state == "included"


async def test_expand_appends_settings_and_runs(db, monkeypatch) -> None:
    settings = {"methods": dict.fromkeys(search_service.SEARCH_METHODS, False)}
    project = await _project(db, settings)
    works = await _graph(db, project.id)

    job_id = await search_service.expand(db, project, [works["cand"].id], "references")
    await db.refresh(project)
    assert project.settings["expanded"] == [
        {"work_id": works["cand"].id, "direction": "references"}
    ]

    # The same ask twice is ignored; a different direction appends, and
    # the cap keeps the list bounded.
    await search_service.expand(db, project, [works["cand"].id, works["weak"].id], "citing")
    await db.refresh(project)
    assert len(project.settings["expanded"]) == 3

    # The started run finished offline (every method is off).
    await jobs._tasks[job_id].task
    row = await jobs.get(db, job_id)
    assert row is not None and row.status == "done"
    assert await jobs.cancel(job_id) is False


class _FakeWorks:
    def __init__(self, keyword_results, semantic_results):
        self._keyword = keyword_results
        self._semantic = semantic_results
        self.keyword_calls: list[int | None] = []
        self.semantic_calls: list[str] = []

    async def search(
        self, filters=None, *, sort=None, page=None, page_size=None, select=None, **kwargs
    ):
        self.keyword_calls.append(page)
        if page == 2:
            return types.SimpleNamespace(results=[])
        return types.SimpleNamespace(results=self._keyword)

    async def search_scoped(
        self, q, *, scope="title_and_abstract", filters=None, params=None, **kwargs
    ):
        self.semantic_calls.append(q)
        if filters:
            raise RuntimeError("semantic search takes no scope filters")
        return types.SimpleNamespace(results=self._semantic)


class _FakeClient:
    def __init__(self, works):
        self.works = works
        self.autocomplete_rows = []

    async def autocomplete(self, q, *, entity_type=None):
        return self.autocomplete_rows


async def test_run_job_keyword_and_semantic(db, monkeypatch) -> None:
    settings = {
        "methods": dict.fromkeys(("references", "citing", "related", "recommended"), False),
    }
    project = MapperProject(
        id="p-run",
        name="Run",
        brief="machine learning for diagnostics",
        query_tree={
            "concepts": [
                {
                    "id": "b1",
                    "enabled": True,
                    "terms": [{"id": "t1", "text": "diagnostics", "enabled": True}],
                }
            ]
        },
        settings=settings,
    )
    db.add(project)
    await db.flush()
    seed = MapperWork(canonical_id="c-run", openalex_id="W1", title="Seed one alpha", tier="full")
    db.add(seed)
    await db.flush()
    db.add(MapperProjectPaper(project_id=project.id, work_id=seed.id, state="core"))
    await db.commit()

    fake = _FakeClient(
        _FakeWorks(
            keyword_results=[
                oa_work(
                    id="https://openalex.org/W7777777777", title="Keyword hit", doi="10.7777/kw"
                )
            ],
            semantic_results=[oa_work(id="W8888888888", title="Semantic hit", doi="10.8888/sm")],
        )
    )

    async def _client(*a, **k):
        return fake

    monkeypatch.setattr(mapper_clients, "openalex", _client)

    job_id = await search_service.start(project.id)
    await jobs._tasks[job_id].task
    db.expire_all()
    await db.refresh(project)
    row = await jobs.get(db, job_id)
    assert row is not None and row.status == "done", row.error if row else None

    # The keyword loop stops after page 1: the fake page came back short
    # (early stop), and both semantic calls ran, unscoped after the 400.
    assert fake.works.keyword_calls == [1]
    # Each semantic query runs twice: the scoped call 400s against the
    # fake and the unscoped retry follows.
    assert fake.works.semantic_calls == [
        "machine learning for diagnostics",
        "machine learning for diagnostics",
        "Seed one alpha",
        "Seed one alpha",
    ]

    stored = (
        (await db.execute(select(MapperWork).execution_options(populate_existing=True)))
        .scalars()
        .all()
    )
    by_oa = {work.openalex_id: work for work in stored}
    assert set(by_oa) == {"W1", "W7777777777", "W8888888888"}

    artifact = await search_service._load_run(db, project.id)
    assert artifact is not None
    assert artifact["lists"]["keyword"] == [by_oa["W7777777777"].id]
    assert artifact["lists"]["semantic"] == [by_oa["W8888888888"].id]
    assert artifact["previous_top50"] == []
    assert artifact["top50"]
    assert artifact["layout"] and artifact["clusters"]
    assert artifact["per_method"]["keyword"] == {"found": 1, "note": None}

    data = await search_service.results(db, project)
    schemas.ResultsOut(**data)
    assert data["run"]["status"] == "done"
    assert data["run"]["job_id"] == job_id
    assert data["run"]["inputs_changed"] is False
    rows = {row["work_id"]: row for row in data["results"]}
    kw = rows[by_oa["W7777777777"].id]
    assert kw["state"] == "candidate"
    assert kw["methods"] == ["keyword"]
    assert kw["signals"]["keyword_rank"] == 1
    assert any(reason["kind"] == "keyword_rank" for reason in kw["reasons"])
    # The excluded-less project lists the seed and both hits.
    assert {rows[w]["state"] for w in rows} == {"core", "candidate"}
    assert data["counts"]["candidates"] == 2


async def test_price_call_mix(db) -> None:
    project = MapperProject(
        id="p-price",
        name="Price",
        brief="question",
        query_tree={
            "concepts": [
                {
                    "id": "b1",
                    "enabled": True,
                    "terms": [{"id": "t1", "text": "ml", "enabled": True}],
                }
            ]
        },
        settings={},
    )
    db.add(project)
    await db.flush()
    seed = MapperWork(canonical_id="c-p1", openalex_id="W1", title="Seed one alpha", tier="full")
    fresh = MapperWork(canonical_id="c-p2", openalex_id="W2", title="Seed two beta", tier="full")
    db.add_all([seed, fresh])
    await db.flush()
    db.add_all(
        [
            MapperProjectPaper(project_id=project.id, work_id=seed.id, state="core"),
            MapperProjectPaper(project_id=project.id, work_id=fresh.id, state="included"),
        ]
    )
    await db.commit()
    # One selection paper has a fresh citing expansion row.
    db.add(
        MapperExpansion(
            work_id=fresh.id,
            direction="citing",
            source="openalex",
            n_results=5,
            expanded_at=datetime.now(UTC),
        )
    )
    await db.commit()

    out = await search_service.price(db, project)
    schemas.SearchPriceOut(**out)
    assert out["calls"] == {
        "search": 2,
        "semantic": 2,
        "filter": 3,
    }  # brief + 1 core seed title; the core seed has no fresh citing row
    # (2 filter pages) and no stored related list (1 filter call).
    assert out["methods"]["keyword"] == pytest.approx(0.002)
    assert out["methods"]["semantic"] == pytest.approx(0.002)
    assert out["methods"]["citing"] == pytest.approx(0.0002)
    assert out["methods"]["related"] == pytest.approx(0.0001)
    assert out["budget_remaining_usd"] is None  # no server key in tests

    # Without the fresh row, two filter pages per selection paper.
    await db.execute(delete(MapperExpansion).where(MapperExpansion.work_id == fresh.id))
    await db.commit()
    out = await search_service.price(db, project)
    assert out["calls"] == {"search": 2, "semantic": 2, "filter": 5}
    assert out["methods"]["citing"] == pytest.approx(0.0004)


async def test_autocomplete(db, monkeypatch) -> None:
    fake = _FakeClient(_FakeWorks([], []))
    fake.autocomplete_rows = [
        types.SimpleNamespace(
            id="https://openalex.org/W1234567890",
            short_id=None,
            display_name="A work about things",
            hint="A work about things: a journal",
            cited_by_count=12,
        ),
        types.SimpleNamespace(
            id=None, short_id="W9999999999", display_name="Another", hint=None, cited_by_count=None
        ),
        types.SimpleNamespace(
            id=None, short_id=None, display_name="No id", hint=None, cited_by_count=0
        ),
    ]

    async def _client(*a, **k):
        return fake

    monkeypatch.setattr(mapper_clients, "openalex", _client)
    rows = await search_service.autocomplete("things")
    assert rows == [
        {
            "openalex_id": "W1234567890",
            "title": "A work about things",
            "hint": "A work about things: a journal",
            "cited_by_count": 12,
        },
        {
            "openalex_id": "W9999999999",
            "title": "Another",
            "hint": None,
            "cited_by_count": None,
        },
    ]
