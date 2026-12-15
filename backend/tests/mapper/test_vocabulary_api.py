"""The vocabulary and topics HTTP routes, offline."""

import pytest
from sqlalchemy import select

from journal_browser.models import MapperArtifact, MapperProject, MapperProjectPaper, MapperWork
from journal_browser.services.mapper import clients, jobs, topics, vocabulary, works


@pytest.fixture(autouse=True)
def _fake_embeds(monkeypatch):
    """No model downloads: keyword vectors as in the other stage tests."""

    async def fake_embed(texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            lowered = text.lower()
            if "blood" in lowered or "pump" in lowered or "oxygen" in lowered:
                out.append([0.9, 0.1])
            else:
                out.append([0.0, 1.0])
        return out

    monkeypatch.setattr(vocabulary, "embed_texts", fake_embed)
    monkeypatch.setattr(works, "embed_texts", fake_embed)


class _HarvestRow:
    def __init__(self, work_id: str, inverted: dict[str, list[int]]) -> None:
        self.id = f"https://openalex.org/{work_id}"
        self.abstract_inverted_index = inverted


class _HarvestOpenAlex:
    """A tiny sample: 12 abstracts over as many pages as asked."""

    def __init__(self) -> None:
        self.calls = 0

    @property
    def works(self):
        return self

    async def search(self, filters=None, *, select=None, page_size=None, page=None, params=None):
        self.calls += 1
        start = ((page or 1) - 1) * 4
        rows = [
            _HarvestRow(
                f"W{900000000 + start + offset}",
                {"blood": [0], "pump": [1], "study": [2], "extra": [10 + offset]},
            )
            for offset in range(4)
            if start + offset < 12
        ]
        return type("Page", (), {"results": rows})


async def _make_project(client, **overrides) -> dict:
    body = {
        "name": "VAD nursing",
        "brief": "Blood pump oxygenator weaning after extracorporeal membrane oxygenation (ECMO).",
    }
    body.update(overrides)
    r = await client.post("/api/v1/mapper/projects", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def _seed_core_paper(client, db, project_id: str) -> None:
    work = MapperWork(
        canonical_id="c-1",
        openalex_id="W222222222",
        title="Blood pump weaning study",
        tier="light",
    )
    db.add(work)
    await db.flush()
    db.add(MapperProjectPaper(project_id=project_id, work_id=work.id, state="core"))
    await db.commit()


async def test_suggest_phrases(mapper_client, db) -> None:
    project = await _make_project(mapper_client)
    r = await mapper_client.post(f"/api/v1/mapper/projects/{project['id']}/vocabulary/phrases")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["n_texts"] == 1  # the brief
    assert data["phrases"], "brief text yields candidates"
    assert len(data["phrases"]) <= 40
    assert {"text", "score", "relevance"} <= set(data["phrases"][0])
    assert any(a["short"] == "ECMO" for a in data["abbreviations"])


async def test_keyness_needs_background(mapper_client) -> None:
    project = await _make_project(mapper_client)
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/vocabulary/keyness",
        json={"terms": ["blood pump"]},
    )
    assert r.status_code == 422


async def test_background_job_then_keyness(mapper_client, db, monkeypatch) -> None:
    project = await _make_project(mapper_client)
    await _seed_core_paper(mapper_client, db, project["id"])
    fake = _HarvestOpenAlex()

    async def fake_openalex(*_a, **_k):
        return fake

    monkeypatch.setattr(clients, "openalex", fake_openalex)
    r = await mapper_client.post(f"/api/v1/mapper/projects/{project['id']}/vocabulary/background")
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    await jobs._tasks[job_id].task
    db.expire_all()
    status = (
        await mapper_client.get(f"/api/v1/mapper/projects/{project['id']}/vocabulary/background")
    ).json()
    assert status["background"]["n"] == 12
    assert status["background"]["seed"] == 42

    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/vocabulary/keyness",
        json={"terms": ["blood pump"]},
    )
    assert r.status_code == 200, r.text
    report = r.json()
    row = report["results"][0]
    assert row["term"] == "blood pump"
    assert row["df_core"] == 1 and row["df_background"] == 12
    # the term is everywhere on both sides: no keyness signal
    assert row["flagged"] is False
    artifact = (
        (await db.execute(select(MapperArtifact).where(MapperArtifact.kind == "keyness")))
        .scalars()
        .one()
    )
    assert artifact.project_id == project["id"]


async def test_checks_and_missing(mapper_client, db, monkeypatch) -> None:
    project = await _make_project(mapper_client)
    await _seed_core_paper(mapper_client, db, project["id"])
    r = await mapper_client.patch(
        f"/api/v1/mapper/projects/{project['id']}",
        json={
            "vocabulary": {
                "concepts": [
                    {"name": "Blood pumps", "terms": [{"text": "blood pump", "state": "candidate"}]}
                ]
            }
        },
    )
    assert r.status_code == 200, r.text

    async def no_openalex(*_a, **_k):
        return None

    # checks with a canned zero-count client: every answer 0, no flags
    async def zero_openalex(*_a, **_k):
        return _ZeroOpenAlex()

    monkeypatch.setattr(clients, "openalex", zero_openalex)
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/vocabulary/checks",
        json={"only": ["blood pump"]},
    )
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["results"][0]["term"] == "blood pump"
    assert report["results"][0]["stem_drift"]["flagged"] is False

    # missing concepts runs on the project's own texts
    monkeypatch.setattr(clients, "openalex", no_openalex)
    r = await mapper_client.post(f"/api/v1/mapper/projects/{project['id']}/vocabulary/missing")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["n_texts"] == 1
    assert isinstance(data["groups"], list)


class _ZeroOpenAlex:
    @property
    def works(self):
        return self

    async def count(self, *, filters=None, **_kw):
        return 0

    async def search(self, filters=None, **_kw):
        return type("Page", (), {"results": []})


async def test_side_by_side_crosswalk_published(mapper_client, db) -> None:
    project = await _make_project(mapper_client)
    work = MapperWork(
        canonical_id="c-top",
        openalex_id="W333333333",
        title="topic work",
        tier="light",
        topics=[
            {"scheme": "mesh", "name": "Oxygenators", "score": 0.9},
            {"scheme": "openalex-topic", "name": "Oxygenators", "score": 0.8},
        ],
    )
    db.add(work)
    await db.flush()
    db.add(MapperProjectPaper(project_id=project["id"], work_id=work.id, state="candidate"))
    await db.commit()

    r = await mapper_client.get(
        f"/api/v1/mapper/projects/{project['id']}/topics/side-by-side",
        params={"work_id": work.id},
    )
    assert r.status_code == 200, r.text
    groups = r.json()["groups"]
    assert len(groups) == 1  # identical labels fuse
    assert {m["name"] for m in groups[0]["members"]} == {"Oxygenators"}

    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/topics/published",
        json={
            "source": "zenodo-8313183",
            "links": [
                {
                    "scheme_a": "asjc",
                    "term_a": "Biomedical Engineering",
                    "scheme_b": "fos",
                    "term_b": "Engineering",
                }
            ],
        },
    )
    assert r.status_code == 200
    assert r.json()["loaded"] == 1

    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/topics/crosswalk",
        json={"with_validation": True},
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert "validation" in data
    assert data["validation"]["spearman"] is None  # no candidate-topic pairs yet


async def test_ground_route(mapper_client, monkeypatch) -> None:
    class FakeOA:
        async def autocomplete(self, query, *, entity_type=None, filters=None):
            return []

        @property
        def keywords(self):
            return self

        async def search(self, *, query=None, select=None, page_size=None):
            return type("Page", (), {"results": []})

    async def fake_openalex(*_a, **_k):
        return FakeOA()

    for source in ("mesh", "pubmed", "ols", "pubtator"):

        async def broken(source=source):
            raise RuntimeError(f"{source} down")

        monkeypatch.setattr(clients, source, broken)
    monkeypatch.setattr(clients, "openalex", fake_openalex)
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{(await _make_project(mapper_client))['id']}/vocabulary/ground",
        json={"terms": ["oxygenator"], "pool": ["oxygenator", "blood pump"]},
    )
    assert r.status_code == 200, r.text
    row = r.json()["terms"][0]
    assert row["term"] == "oxygenator"
    assert row["matches"] == []  # everything unavailable or empty
    assert {u["source"] for u in row["unavailable"]} == {"mesh", "pubmed", "ols", "pubtator"}
    # the pool rides back as similar-term candidates
    assert [s["text"] for s in row["similar"]] == ["blood pump"]


async def test_suggest_phrases_quality_gate(mapper_client, db) -> None:
    """The benchmark failure: one-off n-grams from seed abstracts became
    proposals. Three core papers demand support from two of them, so the
    single-paper phrase goes and the shared phrase stays."""
    project = await _make_project(mapper_client, brief="Blood pump weaning after cardiac surgery.")
    papers = [
        ("Blood pump weaning", "The blood pump was weaned after three days."),
        ("Blood pump cohort", "A blood pump supported the patient."),
        ("ECMO descent", "The weaning protocol was individualized."),
    ]
    for i, (title, abstract) in enumerate(papers):
        work = MapperWork(
            canonical_id=f"cg-{i}",
            openalex_id=f"W{510000000 + i}",
            title=title,
            abstract=abstract,
            tier="light",
        )
        db.add(work)
        await db.flush()
        db.add(MapperProjectPaper(project_id=project["id"], work_id=work.id, state="core"))
    await db.commit()
    r = await mapper_client.post(f"/api/v1/mapper/projects/{project['id']}/vocabulary/phrases")
    assert r.status_code == 200, r.text
    data = r.json()
    texts = [p["text"] for p in data["phrases"]]
    blood = next(p for p in data["phrases"] if p["text"] == "blood pump")
    assert blood["df_core"] == 2  # both papers that mention it
    assert "weaning protocol" not in texts  # one-off from a single paper
    assert not any(any(ch.isdigit() for ch in text) for text in texts)


async def test_phrases_rank_by_keyness_after_background(mapper_client, db, monkeypatch) -> None:
    project = await _make_project(mapper_client)
    await _seed_core_paper(mapper_client, db, project["id"])
    fake = _HarvestOpenAlex()

    async def fake_openalex(*_a, **_k):
        return fake

    monkeypatch.setattr(clients, "openalex", fake_openalex)
    job_id = (
        await mapper_client.post(f"/api/v1/mapper/projects/{project['id']}/vocabulary/background")
    ).json()["job_id"]
    await jobs._tasks[job_id].task
    r = await mapper_client.post(f"/api/v1/mapper/projects/{project['id']}/vocabulary/phrases")
    assert r.status_code == 200, r.text
    phrases = r.json()["phrases"]
    assert phrases
    assert all("log_ratio" in p for p in phrases)
    ratios = [p["log_ratio"] or -20.0 for p in phrases]
    assert ratios == sorted(ratios, reverse=True)  # keyness decides the rank


def test_objective_rerank_keeps_top_share() -> None:
    rows = [
        {"term": f"term {i}", "df_core": 10 - i, "df_background": 100 + i} for i in range(10)
    ] + [{"term": "unseen", "df_core": 0, "df_background": 1}]
    kept = vocabulary._objective_rerank(rows)
    assert len(kept) == 2  # the top 20% of the seed-frequent terms
    assert {row["term"] for row in kept} == {"term 0", "term 1"}


async def test_keyness_objective_approach(db) -> None:
    project = MapperProject(id="p-obj", name="obj", brief="keyness")
    db.add(project)
    work = MapperWork(
        canonical_id="c-obj",
        openalex_id="W777777777",
        title="alpha assay beta buffer charlie cell delta dye echo flow foxtrot gas golf hotel",
        tier="light",
    )
    db.add(work)
    await db.flush()
    db.add(MapperProjectPaper(project_id="p-obj", work_id=work.id, state="core"))
    db.add(
        MapperArtifact(
            project_id="p-obj",
            kind="background",
            key="openalex-sample",
            data={
                "texts": ["alpha assay here"]
                + [f"beta buffer study {i}" for i in range(8)]
                + ["filler text"]
            },
        )
    )
    await db.commit()
    terms = [f"{first} {second}" for first, second in zip(_OBJ_FIRST, _OBJ_SECOND, strict=True)]
    report = await vocabulary.run_keyness(db, project, terms=terms, approach="objective")
    assert report["approach"] == "objective"
    # only the top 20% of seed-frequent terms survive, reranked by
    # background rarity (alpha: 1 text, beta: 8)
    assert [row["term"] for row in report["results"]] == ["alpha assay", "beta buffer"]
    assert [row["df_background"] for row in report["results"]] == [1, 8]


_OBJ_FIRST = ("alpha", "beta", "charlie", "delta", "echo", "foxtrot", "golf", "hotel")
_OBJ_SECOND = ("assay", "buffer", "cell", "dye", "flow", "gas", "group", "hand")


async def test_keyness_rejects_unknown_approach(mapper_client) -> None:
    project = await _make_project(mapper_client)
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/vocabulary/keyness",
        json={"approach": "nope"},
    )
    assert r.status_code == 422
    assert "approach" in r.json()["detail"]


async def test_probe_route(mapper_client, db, monkeypatch) -> None:
    project = await _make_project(mapper_client)
    await _seed_core_paper(mapper_client, db, project["id"])  # W222222222

    class _ProbeOA:
        calls = 0

        @property
        def works(self):
            return self

        async def search(self, filters=None, *, select=None, page_size=None, **_kw):
            _ProbeOA.calls += 1
            row = type("Row", (), {"id": "https://openalex.org/W222222222"})()
            return type("Page", (), {"results": [row], "total": 4321})

    fake = _ProbeOA()

    async def fake_openalex(*_a, **_k):
        return fake

    monkeypatch.setattr(clients, "openalex", fake_openalex)
    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/vocabulary/probe",
        json={"term": "blood pump"},
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"term": "blood pump", "hits": 4321, "core_found": 1, "n_core": 1}
    assert _ProbeOA.calls == 1  # one priced call, ids page included


async def test_crosswalk_embedding_and_consensus_route(mapper_client, db, monkeypatch) -> None:
    async def fake_embed(texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            lowered = text.lower()
            if any(word in lowered for word in ("oxygen", "ecmo", "extracorporeal")):
                out.append([1.0, 0.0])
            else:
                out.append([0.0, 1.0])
        return out

    monkeypatch.setattr(topics, "embed_texts", fake_embed)
    project = await _make_project(mapper_client)
    for i in range(12):
        pair = (
            [
                {"scheme": "mesh", "name": "Oxygenators"},
                {"scheme": "keyword", "name": "ECMO"},
                {"scheme": "openalex-topic", "name": "Extracorporeal circulation"},
            ]
            if i < 6
            else [
                {"scheme": "mesh", "name": "Dialysis"},
                {"scheme": "keyword", "name": "dialysis"},
            ]
        )
        work = MapperWork(
            canonical_id=f"ce-{i}",
            openalex_id=f"W{610000000 + i}",
            title=f"work {i}",
            tier="light",
            topics=pair,
        )
        db.add(work)
        await db.flush()
        db.add(MapperProjectPaper(project_id=project["id"], work_id=work.id, state="candidate"))
    await db.commit()

    r = await mapper_client.post(
        f"/api/v1/mapper/projects/{project['id']}/topics/crosswalk",
        json={"with_embedding": True},
    )
    assert r.status_code == 200, r.text
    embedding = r.json()["embedding"]
    assert embedding["links"] >= 1
    assert all(pair["cosine"] > 0 for pair in embedding["pairs"])

    r = await mapper_client.get(f"/api/v1/mapper/projects/{project['id']}/topics/consensus")
    assert r.status_code == 200, r.text
    groups = r.json()["groups"]
    assert groups, "the co-assignment link makes one group"
    assert all("methods" in g and g["terms"] for g in groups)
