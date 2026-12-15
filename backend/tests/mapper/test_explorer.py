"""Explorer features and connector over the local graph (no network)."""

import math

import pytest

from journal_browser.models import (
    MapperCitationEdge,
    MapperProject,
    MapperProjectPaper,
    MapperWork,
)
from journal_browser.services.mapper import explorer as explorer_service
from journal_browser.services.mapper import works


async def _project(db) -> str:
    db.add(MapperProject(id="p-expl", name="Explorer"))
    await db.commit()
    return "p-expl"


def _work(canonical, doi, openalex, title, refs=None, related=None):
    return MapperWork(
        canonical_id=canonical,
        doi=doi,
        openalex_id=openalex,
        title=title,
        tier="full",
        referenced_openalex_ids=refs or [],
        related_openalex_ids=related or [],
    )


async def _papers(db, project_id, rows):
    for work_id, state, round_no in rows:
        db.add(
            MapperProjectPaper(project_id=project_id, work_id=work_id, state=state, round=round_no)
        )
    await db.commit()


@pytest.fixture(autouse=True)
def _fake_embeddings(monkeypatch):
    """Deterministic 384-dim vectors: derived from the title's first
    character so the similarity math is assertable."""

    async def fake_embed(texts):
        return [[float((ord(text[0]) % 7) + 1) / 8.0] * 384 for text in texts]

    monkeypatch.setattr(works, "embed_texts", fake_embed)


async def test_explorer_features(db) -> None:
    pid = await _project(db)
    core = _work("c1", "10.1234/s1", "W1", "Selection one", refs=["W100"])
    included = _work("c2", "10.1234/s2", "W2", "Selection two")
    cand = _work("c3", "10.1234/c1", "W3", "Candidate", refs=["W100", "W1"])
    excluded = _work("c4", "10.1234/x", "W4", "Excluded")
    doomed = _work("c5", "10.1234/c2", "W5", "Excluded-linked", refs=["W4"])
    db.add_all([core, included, cand, excluded, doomed])
    await db.flush()
    await _papers(
        db,
        pid,
        [
            (core.id, "core", 0),
            (included.id, "included", 1),
            (cand.id, "candidate", 1),
            (excluded.id, "excluded", 0),
            (doomed.id, "candidate", 1),
        ],
    )
    # The candidate also cites selection two through a stored edge.
    db.add(MapperCitationEdge(citing_id=cand.id, cited_id=included.id, source="opencitations"))
    await db.commit()

    view = await explorer_service.explorer_view(db, pid)
    assert [paper["work_id"] for paper in view["selection"]] == [core.id, included.id]
    by_id = {paper["work_id"]: paper for paper in view["candidates"]}

    cand_row = by_id[cand.id]
    features = cand_row["features"]
    # Cites selection one via the reference list, selection two via the edge.
    assert features["out_links"] == 2
    # Salton against the virtual selection paper: shared = {W100} + the
    # stored edge to S2 = 2. The candidate's ref set gains W2 from that
    # edge too, so |refs(cand)| = 3, |refs(virtual)| = 1.
    assert features["cocitation"] == pytest.approx(2 / math.sqrt(3), abs=1e-3)
    # Adamic/Adar over {W100}: cited in the ref sets of 2 project works.
    assert features["coupling"] == pytest.approx(1.0 / math.log(3.0), abs=1e-3)
    assert features["excluded_share"] == 0.0
    assert features["similarity"] is not None
    connections = cand_row["connections"]
    assert {connection["work_id"] for connection in connections} == {core.id, included.id}

    # Every link of this candidate points at the excluded paper.
    assert by_id[doomed.id]["features"]["excluded_share"] == 1.0
    assert by_id[doomed.id]["features"]["out_links"] == 0

    # Rounds: one include in round 1.
    assert view["rounds"] == [{"round": 1, "new_includes": 1}]
    # Both selection papers show in the stored edge list.
    assert [cand.id, included.id] in view["edges"]


async def test_connector_shortest_path_with_hops(db) -> None:
    pid = await _project(db)
    w1 = _work("c1", "10.1234/w1", "W1", "one")
    w2 = _work("c2", "10.1234/w2", "W2", "two")
    w3 = _work("c3", "10.1234/w3", "W3", "three")
    w4 = _work("c4", "10.1234/w4", "W4", "four")
    db.add_all([w1, w2, w3, w4])
    await db.flush()
    await _papers(db, pid, [(w.id, "candidate", 0) for w in (w1, w2, w3, w4)])
    db.add_all(
        [
            MapperCitationEdge(citing_id=w1.id, cited_id=w2.id, source="openalex"),
            MapperCitationEdge(citing_id=w2.id, cited_id=w3.id, source="openalex"),
            MapperCitationEdge(citing_id=w4.id, cited_id=w3.id, source="opencitations"),
        ]
    )
    await db.commit()

    paths = await explorer_service.connector(db, pid, [w1.id], [w4.id])
    assert len(paths) == 1
    assert paths[0]["path"] == [w1.id, w2.id, w3.id, w4.id]
    assert paths[0]["hops"] == ["cites", "cites", "cited_by"]

    # No route: empty.
    island = _work("c5", "10.1234/w5", "W5", "island")
    db.add(island)
    await db.flush()
    db.add(MapperProjectPaper(project_id=pid, work_id=island.id, state="candidate", round=0))
    await db.commit()
    assert await explorer_service.connector(db, pid, [w1.id], [island.id]) == []

    # Unknown ids are dropped.
    assert await explorer_service.connector(db, pid, [999999], [w4.id]) == []


async def test_record_edges_merges_duplicates_in_one_batch(db) -> None:
    """A reference list can name one target twice (linked id and raw DOI);
    one INSERT ... ON CONFLICT must not see the same row twice."""
    from sqlalchemy import select

    from journal_browser.services.mapper import edges

    a = _work("e1", "10.1234/e1", "W901", "Citing")
    b = _work("e2", "10.1234/e2", "W902", "Cited")
    db.add_all([a, b])
    await db.commit()
    batch = [(a.id, b.id, "openalex", False), (a.id, b.id, "openalex", True)]
    assert await edges.record(db, batch) == 1
    row = (await db.execute(select(MapperCitationEdge))).scalars().one()
    assert row.from_reference_list is True


async def test_round_counts_and_citing_stats(db) -> None:
    pid = await _project(db)
    core = _work("c1", "10.1234/s1", "W1", "Selection one")
    included = _work("c2", "10.1234/s2", "W2", "Selection two")
    gone = _work("c3", "10.1234/s3", "W3", "Excluded again")
    db.add_all([core, included, gone])
    await db.flush()
    await _papers(
        db,
        pid,
        [(core.id, "core", 0), (included.id, "included", 2), (gone.id, "excluded", 1)],
    )
    from journal_browser.services.mapper import expansion

    await expansion._save_citing_stats(
        db,
        pid,
        {str(core.id): {"total": 4300, "loaded": 200}, "999999": {"total": 5, "loaded": 5}},
    )

    view = await explorer_service.explorer_view(db, pid)
    # Only currently-included papers count, under their own round.
    assert view["rounds"] == [{"round": 2, "new_includes": 1}]
    # Citing stats surface for selection papers only.
    assert view["citing"] == [{"work_id": core.id, "total": 4300, "loaded": 200}]

    counts = await explorer_service.round_counts(db, pid)
    assert counts == [{"round": 2, "new_includes": 1}]
