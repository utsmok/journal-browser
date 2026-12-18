"""bibliocanon.topics pure methods and services/mapper/topics.py."""

import pytest
from bibliocanon.topics import (
    association_measures,
    coassignment_counts,
    group_topics,
    normalize_label,
    spearman,
)
from sqlalchemy import select

from journal_browser.models import MapperProject, MapperProjectPaper, MapperTopicLink, MapperWork
from journal_browser.services.mapper import topics as topics_service


def test_normalize_label() -> None:
    assert normalize_label("  Blood  Pumps! ") == "blood pumps"
    assert normalize_label("Behçet's disease") == "behcet s disease"
    assert normalize_label("ECMO") == "ecmo"


def test_coassignment_counts_and_measures() -> None:
    works = [
        [
            {"scheme": "mesh", "name": "Oxygenators"},
            {"scheme": "openalex-topic", "name": "oxygenators"},
            {"scheme": "keyword", "name": "ECMO"},
        ],
        [
            {"scheme": "mesh", "name": "Oxygenators"},
            {"scheme": "keyword", "name": "ECMO"},
        ],
        [
            {"scheme": "mesh", "name": "Oxygenators"},
            {"scheme": "keyword", "name": "dialysis"},
        ],
    ]
    pairs = coassignment_counts(works)
    by_key = {(p.scheme_a, p.term_a, p.scheme_b, p.term_b): p for p in pairs}
    # "oxygenators" fuses mesh and openalex-topic on the normalized name:
    # different schemes, same label -> pair with support 1.
    fused = by_key[("mesh", "oxygenators", "openalex-topic", "oxygenators")]
    assert fused.n_both == 1
    # mesh oxygenators x keyword ECMO appears in two works.
    ecmo = by_key[("keyword", "ecmo", "mesh", "oxygenators")]
    assert ecmo.n_both == 2 and ecmo.n_a == 2 and ecmo.n_b == 3
    p_b_given_a, pmi, jaccard = association_measures(ecmo)
    # both ECMO works also carry the MeSH term: conditional probability 1
    assert p_b_given_a == pytest.approx(1.0)
    assert jaccard == pytest.approx(2 / 3)  # 2 of the 3 oxygenator works have ECMO
    # oxygenators sit on every sampled work: co-assignment equals the
    # marginal, so the pair is independent (PMI 0) and the crosswalk
    # keeps it only through the support floor
    assert pmi == pytest.approx(0.0)


def test_spearman_ranks() -> None:
    assert spearman([1, 2, 3, 4], [2, 4, 6, 8]) == pytest.approx(1.0)
    assert spearman([1, 2, 3], [3, 2, 1]) == pytest.approx(-1.0)
    assert spearman([1, 2], [2, 1]) is None  # too few pairs


def test_group_topics_ladder() -> None:
    rows = [
        {"scheme": "mesh", "name": "Oxygenators", "score": 0.9},
        {"scheme": "openalex-topic", "name": "oxygenators", "score": 0.8},
        {"scheme": "keyword", "name": "ECMO", "score": 0.7},
        {"scheme": "keyword", "name": "dialysis", "score": 0.6},
    ]
    # ECMO links to the oxygenator pair through the crosswalk...
    crosswalk = {("keyword", "ecmo"): {("mesh", "oxygenators")}}
    vectors = [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0], [-1.0, 0.0]]
    groups = group_topics(rows, crosswalk=crosswalk, embeddings=vectors, similar_threshold=0.85)
    labels = [sorted(m["name"] for m in g["members"]) for g in groups]
    assert ["ECMO", "Oxygenators", "oxygenators"] in labels
    assert ["dialysis"] in labels
    big = next(g for g in groups if len(g["members"]) == 3)
    assert big["members"][0]["group_method"] == "exact"  # identical labels


def _topic_row(scheme: str, name: str, score: float = 0.5) -> dict[str, str | float]:
    return {"scheme": scheme, "name": name, "score": score}


def _pair(pair: str) -> dict[str, str]:
    scheme, name = pair.split(":", 1)
    return {"scheme": scheme, "name": name}


async def _seed_project(db) -> MapperProject:
    db.add(MapperProject(id="p-top", name="topics"))
    # 25 works per pair: after the 80/20 split both sides keep
    # co-assignment support above MIN_SUPPORT (5).
    for i in range(25):
        db.add(
            MapperWork(
                canonical_id=f"c-{i}",
                openalex_id=f"W{100000000 + i}",
                title=f"work {i}",
                tier="light",
                topics=[_pair("mesh:Oxygenators"), _pair("keyword:ECMO")],
            )
        )
    for i in range(25):
        db.add(
            MapperWork(
                canonical_id=f"d-{i}",
                openalex_id=f"W{200000000 + i}",
                title=f"dialysis work {i}",
                tier="light",
                topics=[_pair("mesh:Dialysis"), _pair("keyword:dialysis")],
            )
        )
    works = (await db.execute(select(MapperWork))).scalars().all()
    for work in works:
        db.add(MapperProjectPaper(project_id="p-top", work_id=work.id, state="candidate"))
    await db.commit()
    return await db.get(MapperProject, "p-top")


async def test_crosswalk_and_holdout(db) -> None:
    project = await _seed_project(db)
    result = await topics_service.build_crosswalk(session=db, project=project)
    assert result["links"] == 2  # oxygenators x ECMO, dialysis x dialysis
    links = (await db.execute(select(MapperTopicLink))).scalars().all()
    top = max(links, key=lambda row: row.pmi)
    assert {top.term_a, top.term_b} == {"oxygenators", "ecmo"}
    assert top.support == 25
    validation = await topics_service.validate_holdout(db, project)
    # both pairs survive the split with support above the floor
    assert validation["pairs_common"] == 2
    # Spearman needs 3+ pairs; two pairs have no rank correlation
    assert validation["spearman"] is None


async def test_side_by_side_groups(db) -> None:
    project = await _seed_project(db)
    await topics_service.build_crosswalk(db, project)
    work = (
        (await db.execute(select(MapperWork).where(MapperWork.openalex_id == "W100000000")))
        .scalars()
        .one()
    )
    # a work with same label in two schemes fuses without any link
    work.topics = [
        _topic_row("mesh", "Oxygenators", 0.9),
        _topic_row("openalex-topic", "Oxygenators", 0.8),
        _topic_row("keyword", "ECMO", 0.7),
    ]
    result = await topics_service.side_by_side(db, project, work)
    # the two Oxygenators rows fuse exactly; ECMO joins through the
    # seeded co-assignment crosswalk
    assert len(result["groups"]) == 1
    assert {m["name"] for m in result["groups"][0]["members"]} == {"Oxygenators", "ECMO"}


async def test_load_published(db) -> None:
    project = MapperProject(id="p-pub", name="pub")
    db.add(project)
    await db.commit()
    loaded = await topics_service.load_published(
        db,
        "p-pub",
        [
            {
                "scheme_a": "asjc",
                "term_a": "Biomedical Engineering",
                "scheme_b": "fos",
                "term_b": "Engineering",
            }
        ],
        "zenodo-8313183",
    )
    assert loaded == 1
    row = (await db.execute(select(MapperTopicLink))).scalars().one()
    assert row.method == "published"
    assert row.term_a == "biomedical engineering"
    assert row.source == "zenodo-8313183"


async def test_embedding_links_stored_and_gated(db, monkeypatch) -> None:
    """DESIGN 547: embedding matches become method=embedding rows, but
    they never enter the query evidence set (DESIGN 561-569)."""

    async def fake_embed(texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            lowered = text.lower()
            if any(word in lowered for word in ("oxygen", "ecmo", "extracorporeal")):
                out.append([1.0, 0.0])
            else:
                out.append([0.0, 1.0])
        return out

    monkeypatch.setattr(topics_service, "embed_texts", fake_embed)
    project = await _seed_project(db)
    work = (
        (await db.execute(select(MapperWork).where(MapperWork.openalex_id == "W100000000")))
        .scalars()
        .one()
    )
    work.topics = [
        _topic_row("mesh", "Oxygenators"),
        _topic_row("keyword", "ECMO"),
        _topic_row("openalex-topic", "Extracorporeal circulation"),
        _topic_row("openalex-concept", "oxygenators"),  # exact label -> no embedding row
    ]
    await db.commit()
    result = await topics_service.build_embedding_links(db, project)
    assert result["links"] == 5  # every cross-scheme, non-identical pair
    rows = (
        (await db.execute(select(MapperTopicLink).where(MapperTopicLink.method == "embedding")))
        .scalars()
        .all()
    )
    assert len(rows) == 5
    assert all(row.pmi == 0.0 and 0.85 <= row.p_b_given_a <= 1.0 for row in rows)
    assert not any(row.term_a.lower() == row.term_b.lower() for row in rows)
    # rebuilding replaces the rows instead of duplicating them
    assert (await topics_service.build_embedding_links(db, project))["links"] == 5
    # the evidence gate (exact/published/co-assignment only) never sees them
    gate = await topics_service._crosswalk_map(db, project.id)
    assert ("openalex-topic", "Extracorporeal circulation") not in gate


async def test_consensus_groups(db) -> None:
    project = await _seed_project(db)
    await topics_service.build_crosswalk(db, project)
    db.add(
        MapperTopicLink(
            project_id=None,
            scheme_a="mesh",
            term_a="dialysis",
            scheme_b="fos",
            term_b="renal",
            p_b_given_a=1.0,
            pmi=0.0,
            method="published",
        )
    )
    await db.commit()
    out = await topics_service.consensus_groups(db, project)
    by_terms = {tuple(sorted(group["terms"])): group for group in out["groups"]}
    renal = by_terms[("dialysis", "dialysis", "renal")]
    assert renal["label"] == "dialysis"  # the most connected label
    assert renal["sources"] == ["fos", "keyword", "mesh"]
    assert renal["support"] == 2  # one co-assignment link + one published link
    assert renal["methods"] == ["co-assignment", "published"]
    assert ("ecmo", "oxygenators") in by_terms  # the other pair stays its own group
