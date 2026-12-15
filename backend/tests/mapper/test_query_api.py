"""Query-stage HTTP surface: preview, counts, suggest, price, with a
fake OpenAlex client (no live HTTP)."""

import json
from typing import Any

import pytest
from bibliofabric.openalex.models import GroupByBucket
from sqlalchemy import select

from journal_browser.config import reset_settings_cache
from journal_browser.models import MapperProjectEvent, MapperProjectPaper, MapperWork
from journal_browser.services.mapper import query as query_service

TREE = {
    "concepts": [
        {
            "id": "b1",
            "enabled": True,
            "terms": [
                {"id": "t1", "text": "renal", "mode": "stem", "enabled": True},
                {"id": "t2", "text": "dialysis", "mode": "stem", "enabled": True},
            ],
        }
    ]
}

QUERY_FILTER = {"is_retracted": False, "title_and_abstract.search": "(renal|dialysis)"}


class FakePage:
    def __init__(
        self, results: list[Any], total: int | None = None, next_cursor: str | None = None
    ):
        self.results = results
        self.total = total if total is not None else len(results)
        self.next_cursor = next_cursor


class FakeWorks:
    """works resource stand-in: pre-programmed counts, search pages and
    a year group_by; raises on an unexpected count so tests fail loudly."""

    def __init__(
        self,
        counts: dict[str, int],
        search_pages: list[tuple[list[Any], int]] | None = None,
        years: list[tuple[int, int]] | None = None,
    ) -> None:
        self.works = self  # the service calls client.works.*
        self.counts = counts
        self.search_pages = search_pages or []
        self.years = years or []
        self.search_calls: list[dict[str, Any]] = []
        self.group_by_calls: list[dict[str, Any]] = []

    async def count(self, filters: Any = None, **kw: Any) -> int:
        key = json.dumps(filters, sort_keys=True, default=str)
        if key not in self.counts:
            raise AssertionError(f"unexpected count filters: {key}")
        return self.counts[key]

    async def search(
        self, filters: Any = None, cursor: Any = None, page_size: Any = None, **kw: Any
    ) -> FakePage:
        self.search_calls.append({"filters": filters, "cursor": cursor, "page_size": page_size})
        results, total = self.search_pages[len(self.search_calls) - 1]
        more = len(self.search_calls) < len(self.search_pages)
        return FakePage(results, total=total, next_cursor="c2" if more else None)

    async def group_by(self, field: str, filters: Any = None, **kw: Any) -> FakePage:
        self.group_by_calls.append({"field": field, "filters": filters})
        buckets = [
            GroupByBucket(key=str(year), key_display_name=str(year), count=count, groups=[])
            for year, count in self.years
        ]
        return FakePage(buckets)


@pytest.fixture
async def mapper_client(client, monkeypatch):
    monkeypatch.setenv("JB_ENABLE_MAPPER", "true")
    reset_settings_cache()
    yield client
    reset_settings_cache()


@pytest.fixture
def fake_openalex(monkeypatch):
    def _install(fake: FakeWorks) -> FakeWorks:
        async def _client(*a: Any, **k: Any) -> FakeWorks:
            return fake

        monkeypatch.setattr(query_service.mapper_clients, "openalex", _client)
        return fake

    return _install


async def _make_project(client, **overrides) -> dict[str, Any]:
    body: dict[str, Any] = {"name": "MCL review", "brief": "Blood damage in pediatric support"}
    body.update(overrides)
    r = await client.post("/api/v1/mapper/projects", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def _add_core_work(db, project_id: str, *, title: str, abstract: str | None = None) -> int:
    work = MapperWork(
        canonical_id=f"c-{title[:12]}",
        title=title,
        abstract=abstract,
        tier="light",
        year=2023,
    )
    db.add(work)
    await db.flush()
    db.add(MapperProjectPaper(project_id=project_id, work_id=work.id, state="core", round=0))
    await db.commit()
    return work.id


async def test_preview_compiles_locally(mapper_client) -> None:
    project = await _make_project(mapper_client)
    mixed = {"concepts": [{"id": "b1", "terms": [{"text": "a", "field": "title"}, {"text": "b"}]}]}
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/query/preview", json={"tree": mixed}
    )
    assert r.status_code == 200
    data = r.json()
    assert data["filter"] == {"title.search": '("a")', "title_and_abstract.search": '("b")'}
    assert data["warnings"] and "b1" in data["warnings"][0]
    assert data["scope"] == {"is_retracted": False}
    assert data["n_terms"] == 2
    # target-specific syntax for the three free databases
    assert data["dialects"]["pubmed"]["query"] == '("a"[ti] OR "b"[tiab])'
    assert data["dialects"]["epmc"]["query"] == '("a"[TITLE] OR "b")'
    assert data["dialects"]["s2"]["query"] == '("a" | "b")'
    assert any("title" in w for w in data["dialects"]["s2"]["warnings"])

    # no body: compile the stored (empty) tree
    r = await mapper_client.post(f"/api/v1/mapper/projects/{project['id']}/query/preview", json={})
    assert r.status_code == 200
    assert r.json()["filter"] == {}


async def test_counts_with_fake_openalex(mapper_client, fake_openalex, db) -> None:
    project = await _make_project(mapper_client)
    renal_id = await _add_core_work(db, project["id"], title="Renal replacement therapy")
    orphan_id = await _add_core_work(db, project["id"], title="Aviation safety")
    fake = fake_openalex(
        FakeWorks(
            counts={
                json.dumps(
                    {"is_retracted": False, "title_and_abstract.search": "renal"}, sort_keys=True
                ): 100,
                json.dumps(
                    {"is_retracted": False, "title_and_abstract.search": "dialysis"}, sort_keys=True
                ): 50,
                json.dumps(
                    {"is_retracted": False, "title_and_abstract.search": "(renal)"},
                    sort_keys=True,
                ): 100,
                json.dumps(
                    {"is_retracted": False, "title_and_abstract.search": "(dialysis)"},
                    sort_keys=True,
                ): 50,
                # minus-node counts: without the single block, scope only
                json.dumps({"is_retracted": False}, sort_keys=True): 2_000_000,
                json.dumps(QUERY_FILTER, sort_keys=True): 140,
            },
            years=[(2023, 10), (2022, 5)],
        )
    )
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/query/counts", json={"tree": TREE}
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["empty"] is False
    assert data["total"] == 140
    assert data["query_string"] == "(renal|dialysis)"
    counts_by_term = {row["id"]: row for row in data["per_term"]}
    assert counts_by_term["t1"]["count"] == 100
    assert counts_by_term["t2"]["count"] == 50
    assert counts_by_term["t1"]["core"] == 1  # the renal core paper
    # unique yield: disabling t1 drops 140-50 hits; locally only the
    # renal paper enters through t1 alone
    assert counts_by_term["t1"]["unique"] == 90
    assert counts_by_term["t1"]["unique_local"] == 1
    assert counts_by_term["t2"]["unique"] == 40
    assert counts_by_term["t2"]["unique_local"] == 0
    assert data["per_block"][0]["count"] == 140
    assert data["per_block"][0]["core"] == 1
    assert data["per_block"][0]["refine"] is False  # a core paper matches
    assert data["per_block"][0]["unique"] == 0  # AND blocks keep every hit
    assert data["per_block"][0]["expand"] == 2_000_000 - 140
    assert data["per_block"][0]["expand_local"] == 1  # the orphan paper
    assert data["years"][0]["year"] == 2023
    missed = {row["work_id"]: row for row in data["core"]["missed"]}
    assert set(missed) == {orphan_id}
    assert missed[orphan_id]["missing_blocks"] == ["b1"]
    assert data["core"]["per_block"]["b1"] == [renal_id]
    # repair candidates: grams of the missed paper, rarest first
    candidates = missed[orphan_id]["candidates"]
    assert candidates[0]["text"] == "aviation safety"
    assert all(row["source"] == "term" for row in candidates)
    # group_by rode along on the full query filter
    assert fake.group_by_calls[0]["filters"] == QUERY_FILTER

    # the run lands in the project log with queries, counts and cost
    rows = (await db.execute(select(MapperProjectEvent))).scalars().all()
    event = next(row for row in rows if row.kind == "query.counts")
    assert event.payload["total"] == 140
    assert event.payload["per_term"] == {"t1": 100, "t2": 50}
    assert event.payload["per_block"] == {"b1": 140}
    assert event.payload["queries"]["openalex"] == "(renal|dialysis)"
    assert event.payload["queries"]["pubmed"] == "(renal[tiab] OR dialysis[tiab])"
    assert event.payload["queries"]["epmc"] == "(renal OR dialysis)"
    assert event.payload["queries"]["s2"] == "(renal | dialysis)"
    assert event.payload["calls"] == {"search": 8}
    assert event.payload["usd"] > 0


async def test_counts_refine_flag_and_empty_tree(mapper_client, fake_openalex, db) -> None:
    project = await _make_project(mapper_client)
    await _add_core_work(db, project["id"], title="Aviation safety")
    fake_openalex(
        FakeWorks(
            counts={
                json.dumps(
                    {"is_retracted": False, "title_and_abstract.search": "renal"}, sort_keys=True
                ): 300,
                json.dumps(
                    {"is_retracted": False, "title_and_abstract.search": "dialysis"}, sort_keys=True
                ): 200,
                json.dumps(
                    {"is_retracted": False, "title_and_abstract.search": "(renal)"},
                    sort_keys=True,
                ): 300,
                json.dumps(
                    {"is_retracted": False, "title_and_abstract.search": "(dialysis)"},
                    sort_keys=True,
                ): 200,
                json.dumps({"is_retracted": False}, sort_keys=True): 10_000,
                json.dumps(
                    {"is_retracted": False, "title_and_abstract.search": "(renal|dialysis)"},
                    sort_keys=True,
                ): 500,
            }
        )
    )
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/query/counts", json={"tree": TREE}
    )
    data = r.json()
    block = data["per_block"][0]
    assert block["count"] == 500 and block["core"] == 0
    assert block["refine"] is True
    assert data["refine"][0]["id"] == "b1"

    empty = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/query/counts", json={"tree": {"concepts": []}}
    )
    assert empty.status_code == 200
    assert empty.json()["empty"] is True


async def test_suggest_rm3_and_not_candidates(mapper_client, fake_openalex, db) -> None:
    from bibliofabric.openalex.models import Work as OaWork

    project = await _make_project(mapper_client)
    pages = (
        [
            OaWork(
                id="W1",
                title="Organ on a chip kidney perfusion",
                abstract_inverted_index={"mock": [0], "loop": [1]},
            ),
            OaWork(
                id="W2",
                title="Organ on a chip kidney perfusion",
                abstract_inverted_index={},
            ),
            OaWork(id="W3", title="Renal dialysis machine", abstract_inverted_index={}),
        ],
        3,
    )
    fake_openalex(FakeWorks(counts={}, search_pages=[pages]))

    # three excluded papers about simulation, three others without
    for state, title in [("excluded", "Numerical simulation of flow")] * 3 + [
        ("candidate", "Bedside nursing care"),
        ("candidate", "Follow-up of transplant recipients"),
        ("core", "Renal replacement in the ICU"),
    ]:
        work = MapperWork(canonical_id=f"c-{title[:10]}", title=title, tier="light")
        db.add(work)
        await db.flush()
        db.add(MapperProjectPaper(project_id=project["id"], work_id=work.id, state=state, round=0))
    await db.commit()

    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/query/suggest", json={"tree": TREE}
    )
    assert r.status_code == 200, r.text
    data = r.json()
    texts = {row["text"] for row in data["rm3"]}
    assert "organ chip" in texts  # df 2, new to the query
    assert "renal" not in texts and "dialysis" not in texts  # already in the query
    assert all(row["works"] >= 2 for row in data["rm3"])
    not_texts = {row["text"]: row for row in data["not_candidates"]}
    assert "simulation" in not_texts
    assert not_texts["simulation"]["works"] == 3
    assert not_texts["simulation"]["source"] == "excluded"


async def test_price_endpoint(mapper_client) -> None:
    project = await _make_project(mapper_client)
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/query/price",
        json={"action": "counts", "tree": TREE},
    )
    assert r.status_code == 200
    data = r.json()
    # 2 per term and block, plus total and years: 2*(2+1)+2
    assert data["calls"] == {"search": 8}
    assert data["usd"] == pytest.approx(0.008)

    # without a body, the stored tree is priced
    await mapper_client.patch(f"/api/v1/mapper/projects/{project['id']}", json={"query_tree": TREE})
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/query/price", json={"action": "counts"}
    )
    assert r.json()["calls"] == {"search": 8}

    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/query/price",
        json={"action": "harvest", "total": 401},
    )
    data = r.json()
    assert data["pages"] == 5  # ceil(401 / 100)
    assert data["calls"] == {"search": 5}
    assert data["usd"] == pytest.approx(0.005)


async def test_suggest_specificity_filters_background_words(
    mapper_client, fake_openalex, db
) -> None:
    """Words common in the background corpus are not specific to the
    query result and must not surface as expansion terms."""
    from bibliofabric.openalex.models import Work as OaWork

    project = await _make_project(mapper_client)
    pages = (
        [
            OaWork(
                id=f"W{i}",
                title=title,
                abstract_inverted_index={"mock": [0], "loop": [1]},
            )
            for i, title in enumerate(
                ["Malaria vaccine trial"] * 4 + ["Malaria tafenoquine trial"] * 2
            )
        ],
        6,
    )
    fake_openalex(FakeWorks(counts={}, search_pages=[pages]))
    # background: five malaria papers outside the query, five unrelated
    for state, title in [("excluded", "Malaria bednet coverage")] * 5 + [
        ("excluded", "Hospital roster software")
    ] * 5:
        work = MapperWork(canonical_id=f"c-{title[:10]}-{state}", title=title, tier="light")
        db.add(work)
        await db.flush()
        db.add(MapperProjectPaper(project_id=project["id"], work_id=work.id, state=state, round=0))
    await db.commit()

    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/query/suggest", json={"tree": TREE}
    )
    assert r.status_code == 200, r.text
    data = r.json()
    by_text = {row["text"]: row for row in data["rm3"]}
    # "malaria" sits in half the background corpus: not specific
    assert "malaria" not in by_text
    assert "tafenoquine" in by_text  # absent from the background
    assert by_text["tafenoquine"]["mode"] == "stem"
    assert "malaria vaccine" in by_text  # bigram, phrase mode
    assert by_text["malaria vaccine"]["mode"] == "phrase"


async def test_export_query_logs_event(mapper_client, db) -> None:
    project = await _make_project(mapper_client)
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/query/export",
        json={"query": '(("renal" | "dialysis"))'},
    )
    assert r.status_code == 204
    rows = (await db.execute(select(MapperProjectEvent))).scalars().all()
    event = next(row for row in rows if row.kind == "query.export")
    assert event.payload["query"] == '(("renal" | "dialysis"))'
