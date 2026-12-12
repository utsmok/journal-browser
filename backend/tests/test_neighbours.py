"""The journal neighbourhood map (services/neighbours.py): topic and
co-citation neighbours merged into one laid-out graph, the topic-only
fallback for journals without cited-reference data, and the 404s that
keep the section hidden."""

import pytest
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.models import Journal, JournalFlags
from test_cited_api import ISSN_A, ISSN_B, cited_api  # noqa: F401

DIM = 384

GROUP_THEORY = [
    {
        "id": "T1",
        "display_name": "Finite Group Theory Research",
        "count": 405,
        "subfield": "Discrete Mathematics and Combinatorics",
    }
]
AI = [
    {
        "id": "T2",
        "display_name": "Machine Learning Research",
        "count": 900,
        "subfield": "Artificial Intelligence",
    }
]


def _unit(*basis: int) -> list[float]:
    """Unit vector mixing the given basis axes (e.g. _unit(0) = e0)."""
    vec = [1.0 / len(basis) if i in basis else 0.0 for i in range(DIM)]
    norm = sum(v * v for v in vec) ** 0.5
    return [v / norm for v in vec]


def _at_cosine(cos: float, i: int, j: int) -> list[float]:
    """Unit vector with cosine `cos` to e_i, spread along e_j."""
    vec = [0.0] * DIM
    vec[i] = cos
    vec[j] = (1.0 - cos * cos) ** 0.5
    return vec


def _flag(institution_id: int, issn_l: str, works: int) -> JournalFlags:
    return JournalFlags(
        institution_id=institution_id,
        issn_l=issn_l,
        works_count=works,
        works_window_plus=10,
        deal_covered=False,
        deal_cap_reached=False,
        openaire_diamond=False,
        browse_excluded=False,
    )


@pytest.fixture
async def map_journals(cited_api, db):  # noqa: F811
    """The cited fixture plus embeddings/topics/flags: Journal A (focus,
    e0), Journal B (e0: identical topic profile, and co-cited with A by
    citing work w1), Journal C (cosine 0.9 to e0, spread on e1: a topic
    neighbour one PCA-spread axis away)."""
    ut = cited_api
    rows = {
        r.issn_l: r
        for r in (
            await db.execute(select(Journal).where(Journal.issn_l.in_([ISSN_A, ISSN_B])))
        ).scalars()
    }
    a = rows[ISSN_A]
    a.embedding = _unit(0)
    a.topics = GROUP_THEORY
    ISSN_C = "3333-3333"
    db.add(
        journal_factory(
            ISSN_B,
            openalex_id="S2222222222",
            title="Journal B",
            embedding=_unit(0),
            topics=GROUP_THEORY,
        )
    )
    db.add(journal_factory(ISSN_C, embedding=_at_cosine(0.9, 0, 1), topics=AI))
    await db.flush()
    db.add_all(
        [_flag(ut.id, issn, works) for issn, works in ((ISSN_A, 7), (ISSN_B, 5), (ISSN_C, 3))]
    )
    await db.commit()
    return ut, ISSN_C


@requires_db
async def test_neighbourhood_merges_topic_and_cocitation(map_journals, client):
    ut, _issn_c = map_journals
    resp = await client.get(f"/api/v1/{ut.code}/journals/{ISSN_A}/neighbours")
    assert resp.status_code == 200
    body = resp.json()
    assert body["focus"]["issn_l"] == ISSN_A
    assert body["focus"]["via"] == []
    assert body["focus"]["field"] == "Discrete Mathematics and Combinatorics"

    nodes = {n["issn_l"]: n for n in body["nodes"]}
    assert set(nodes) == {ISSN_B, "3333-3333"}
    # Journal B: embedding-identical to the focus AND co-cited with it
    # (w1 cites both), so it carries both signals.
    b = nodes[ISSN_B]
    assert b["similarity"] == pytest.approx(1.0)
    assert b["co_citing_works"] == 1
    assert b["co_cosine"] == pytest.approx(0.5)  # 1/sqrt(2 citing * 2 citing)
    assert b["via"] == ["topic", "cocitation"]
    assert b["works"] == 5
    assert b["field"] == "Discrete Mathematics and Combinatorics"
    # Journal C: topic neighbour only, no cited-reference facts.
    c = nodes["3333-3333"]
    assert c["similarity"] == pytest.approx(0.9, abs=1e-6)
    assert c["co_citing_works"] is None
    assert c["via"] == ["topic"]
    assert c["field"] == "Artificial Intelligence"

    edges = {(e["a"], e["b"], e["kind"]): e["weight"] for e in body["edges"]}
    assert edges[(ISSN_A, ISSN_B, "topic")] == pytest.approx(1.0)
    assert edges[(ISSN_A, ISSN_B, "cocitation")] == pytest.approx(0.5)
    assert edges[(ISSN_A, "3333-3333", "topic")] == pytest.approx(0.9, abs=1e-6)
    # B and C sit 0.9 cosine apart, inside the semantic-search band, so
    # their node-node edge is in.
    assert edges[(ISSN_B, "3333-3333", "topic")] == pytest.approx(0.9, abs=1e-6)

    # The PCA layout lands inside the view box the frontend draws.
    for node in [body["focus"], *body["nodes"]]:
        assert 0 <= node["x"] <= 720
        assert 0 <= node["y"] <= 460


@requires_db
async def test_neighbourhood_topic_only_without_cited_data(map_journals, client):
    ut, issn_c = map_journals
    # Journal C has embeddings but no facts, so its map drops the
    # co-citation half entirely.
    resp = await client.get(f"/api/v1/{ut.code}/journals/{issn_c}/neighbours")
    assert resp.status_code == 200
    body = resp.json()
    assert body["focus"]["issn_l"] == issn_c
    assert {n["issn_l"] for n in body["nodes"]} == {ISSN_A, ISSN_B}
    assert all(n["co_citing_works"] is None for n in body["nodes"])
    assert {e["kind"] for e in body["edges"]} == {"topic"}


@requires_db
async def test_neighbourhood_hidden_without_data(cited_api, client):  # noqa: F811
    ut = cited_api
    # No such journal: 404, the section stays hidden.
    resp = await client.get(f"/api/v1/{ut.code}/journals/0000-0000/neighbours")
    assert resp.status_code == 404
