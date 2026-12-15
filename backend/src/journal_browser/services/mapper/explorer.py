"""Explorer features over the local graph (no network).

The scores themselves are computed in the browser
(``lib/mapper/scoring.ts``) from the per-score features this module
returns, so every number maps to one table column and no score is a
black box (DESIGN.md, "Network explorer"). Everything is derived from
stored data: ``mapper_citation_edges``, the works' reference lists, and
the work embeddings for the Rocchio similarity.

Feature definitions:

- ``out_links`` / ``in_links``: how many selection papers the candidate
  cites / is cited by. A link is a stored edge or a reference-list hit
  (the candidate's ``referenced_openalex_ids`` naming the selection's
  OpenAlex id), so works linked only through Crossref or OpenCitations
  edges count too.
- ``cocitation``: Salton index between the candidate and a virtual paper
  that cites every selection paper (Inciteful's measure).
- ``coupling``: Adamic/Adar weight of the references the candidate
  shares with the selection; references cited by many works in the
  project count less.
- ``similarity``: cosine between the candidate's embedding and the
  Rocchio vector (core centroid + 0.75 x included centroid - 0.15 x
  excluded centroid).
- ``excluded_share``: the share of the candidate's links whose other end
  is an excluded paper (the rank penalty).

``connector`` answers "what bridges A and B" with breadth-first shortest
citation paths over the same local graph.
"""

import logging
import math
from collections import deque
from itertools import pairwise
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import MapperProjectPaper, MapperWork
from . import edges as edges_service
from . import expansion, projects, works

logger = logging.getLogger(__name__)

#: Nodes the connector may visit before it stops (a pathological graph
#: must not hang the request).
CONNECTOR_NODE_CAP = 20_000


async def explorer_view(session: AsyncSession, project_id: str) -> dict[str, Any]:
    """Selection, ranked-elsewhere candidates with features, stored edges
    among them, and the per-round include counts for the stopping line."""
    pairs = await projects.papers(session, project_id)
    selection: list[tuple[Any, MapperWork]] = []
    candidates: list[tuple[Any, MapperWork]] = []
    excluded: list[tuple[Any, MapperWork]] = []
    rounds: dict[int, int] = {}
    for paper, work in pairs:
        if paper.state in ("core", "included"):
            selection.append((paper, work))
        elif paper.state == "candidate":
            candidates.append((paper, work))
        elif paper.state == "excluded":
            excluded.append((paper, work))
        if paper.state == "included":
            rounds[paper.round] = rounds.get(paper.round, 0) + 1

    shown_ids = [work.id for _p, work in selection] + [work.id for _p, work in candidates]
    touching = await edges_service.edges_touching(session, shown_ids)
    by_id: dict[int, MapperWork] = {work.id: work for _p, work in pairs}

    await works.ensure_embeddings(session, shown_ids)
    embeddings = await _embedding_map(session, shown_ids)
    rocchio = _rocchio(
        [
            embeddings[work.id]
            for _p, work in selection
            if _p.state == "core" and work.id in embeddings
        ],
        [
            embeddings[work.id]
            for _p, work in selection
            if _p.state == "included" and work.id in embeddings
        ],
        [embeddings[work.id] for _p, work in excluded if work.id in embeddings],
    )

    ref_sets = _ref_sets(by_id, touching)
    degree = _reference_degree(ref_sets)
    features = {
        work.id: _candidate_features(
            work,
            [s_work for _p, s_work in selection],
            [e_work for _p, e_work in excluded],
            ref_sets,
            degree,
            touching,
            rocchio,
            embeddings.get(work.id),
        )
        for _p, work in candidates
    }

    shown_set = set(shown_ids)
    graph_edges = [
        [edge.citing_id, edge.cited_id]
        for edge in touching
        if edge.citing_id in shown_set and edge.cited_id in shown_set
    ]
    stats = await expansion.load_citing_stats(session, project_id)
    selection_ids = {work.id for _p, work in selection}
    citing = [
        {"work_id": int(work_id), "total": row["total"], "loaded": row["loaded"]}
        for work_id, row in sorted(stats.items(), key=lambda item: int(item[0]))
        if int(work_id) in selection_ids
    ]
    return {
        "selection": [_paper_out(paper, work) for paper, work in selection],
        "candidates": [
            {
                **_paper_out(paper, work),
                "features": features[work.id]["features"],
                "connections": features[work.id]["connections"],
            }
            for paper, work in candidates
        ],
        "edges": graph_edges,
        "rounds": [
            {"round": round_no, "new_includes": count} for round_no, count in sorted(rounds.items())
        ],
        "citing": citing,
    }


async def round_counts(session: AsyncSession, project_id: str) -> list[dict[str, int]]:
    """New includes per round (the bottom bar's round breakdown), one
    count per round that has included papers, oldest first. Stored data
    only; the same numbers the explorer view returns as ``rounds``."""
    result = await session.execute(
        select(MapperProjectPaper.round, func.count())
        .where(
            MapperProjectPaper.project_id == project_id,
            MapperProjectPaper.state == "included",
        )
        .group_by(MapperProjectPaper.round)
        .order_by(MapperProjectPaper.round)
    )
    return [{"round": round_no, "new_includes": count} for round_no, count in result.all()]


def _paper_out(paper: Any, work: MapperWork) -> dict[str, Any]:
    """The paper row the API returns (summary plus state and round)."""
    return {
        "work_id": work.id,
        "state": paper.state,
        "round": paper.round,
        "title": work.title,
        "year": work.year,
        "type": work.type,
        "venue": work.venue,
        "doi": work.doi,
        "openalex_id": work.openalex_id,
        "cited_by": work.cited_by or {},
        "sources": work.sources or [],
        "is_retracted": work.is_retracted,
    }


def _ref_sets(by_id: dict[int, MapperWork], touching: list[Any]) -> dict[int, set[str]]:
    """OpenAlex-id reference set per work: the stored reference list plus
    the OpenAlex ids of works its stored edges point at (edges found by
    other sources name works the reference list may lack)."""
    ref_sets: dict[int, set[str]] = {
        work_id: set(work.referenced_openalex_ids or []) for work_id, work in by_id.items()
    }
    for edge in touching:
        cited = by_id.get(edge.cited_id)
        if cited is not None and cited.openalex_id:
            ref_sets.setdefault(edge.citing_id, set()).add(cited.openalex_id)
    return ref_sets


def _reference_degree(ref_sets: dict[int, set[str]]) -> dict[str, int]:
    """How many works in the project cite each reference (the
    Adamic/Adar denominator)."""
    degree: dict[str, int] = {}
    for refs in ref_sets.values():
        for ref in refs:
            degree[ref] = degree.get(ref, 0) + 1
    return degree


def _candidate_features(
    work: MapperWork,
    selection: list[MapperWork],
    excluded: list[MapperWork],
    ref_sets: dict[int, set[str]],
    degree: dict[str, int],
    touching: list[Any],
    rocchio: list[float] | None,
    embedding: list[float] | None,
) -> dict[str, Any]:
    """The feature row of one candidate, plus its selection connections
    for the inspector."""
    refs = ref_sets.get(work.id, set())
    out_edges = {(e.citing_id, e.cited_id): e for e in touching if e.citing_id == work.id}
    in_edges = {(e.citing_id, e.cited_id): e for e in touching if e.cited_id == work.id}

    out_links = 0
    in_links = 0
    cocitation = 0.0
    coupling = 0.0
    connections: list[dict[str, Any]] = []
    for sel in selection:
        sel_refs = ref_sets.get(sel.id, set())
        out_pair = out_edges.get((work.id, sel.id))
        in_pair = in_edges.get((sel.id, work.id))
        out_hit = out_pair is not None or (sel.openalex_id and sel.openalex_id in refs)
        in_hit = in_pair is not None or (work.openalex_id and work.openalex_id in sel_refs)
        if out_hit:
            out_links += 1
        if in_hit:
            in_links += 1
        if out_hit or in_hit:
            sources = sorted({e.source for e in (out_pair, in_pair) if e is not None})
            connections.append(
                {
                    "work_id": sel.id,
                    "cites": bool(out_hit),
                    "cited_by": bool(in_hit),
                    "sources": sources,
                }
            )
        shared = refs & sel_refs
        cocitation += len(shared) + (1 if out_pair is not None else 0)
        coupling += sum(_adamic_weight(ref, degree) for ref in shared)

    virtual_refs: set[str] = set()
    for sel in selection:
        virtual_refs |= ref_sets.get(sel.id, set())
    cocitation = _salton(cocitation, len(refs), len(virtual_refs))

    links_total, links_excluded = _excluded_links(
        work, selection, excluded, ref_sets, out_edges, in_edges
    )
    excluded_share = links_excluded / links_total if links_total else 0.0

    similarity = _cosine(embedding, rocchio) if embedding and rocchio else None
    return {
        "features": {
            "out_links": out_links,
            "in_links": in_links,
            "cocitation": round(cocitation, 4),
            "coupling": round(coupling, 4),
            "similarity": round(similarity, 4) if similarity is not None else None,
            "excluded_share": round(excluded_share, 4),
            "year": work.year,
        },
        "connections": connections,
    }


def _excluded_links(
    work: MapperWork,
    selection: list[MapperWork],
    excluded: list[MapperWork],
    ref_sets: dict[int, set[str]],
    out_edges: dict[Any, Any],
    in_edges: dict[Any, Any],
) -> tuple[int, int]:
    """Link events to the selection and to excluded papers: stored edges
    and reference-list hits both count."""
    refs = ref_sets.get(work.id, set())
    total = 0
    to_excluded = 0
    for sel in selection:
        hit = (
            out_edges.get((work.id, sel.id)) is not None
            or (sel.openalex_id and sel.openalex_id in refs)
            or in_edges.get((sel.id, work.id)) is not None
            or (work.openalex_id and work.openalex_id in ref_sets.get(sel.id, set()))
        )
        if hit:
            total += 1
    for other in excluded:
        hit = (
            out_edges.get((work.id, other.id)) is not None
            or (other.openalex_id and other.openalex_id in refs)
            or in_edges.get((other.id, work.id)) is not None
            or (work.openalex_id and work.openalex_id in ref_sets.get(other.id, set()))
        )
        if hit:
            total += 1
            to_excluded += 1
    return total, to_excluded


def _adamic_weight(ref: str, degree: dict[str, int]) -> float:
    """1/log(1 + degree): references many works share count less."""
    return 1.0 / math.log(1.0 + degree.get(ref, 1))


def _salton(shared: float, left: int, right: int) -> float:
    """|A n B| / sqrt(|A| x |B|); 0 when a side is empty."""
    if not left or not right:
        return 0.0
    return shared / math.sqrt(left * right)


def _rocchio(
    core: list[list[float]],
    included: list[list[float]],
    excluded: list[list[float]],
) -> list[float] | None:
    """core centroid + 0.75 x included centroid - 0.15 x excluded
    centroid (DESIGN.md score table)."""
    core_mean = _mean_vector(core)
    included_mean = _mean_vector(included)
    excluded_mean = _mean_vector(excluded)
    if core_mean is None and included_mean is None:
        return None
    size = len(core_mean or included_mean or [])
    vector = [0.0] * size
    for source, weight in ((core_mean, 1.0), (included_mean, 0.75), (excluded_mean, -0.15)):
        if source is None:
            continue
        for index, value in enumerate(source):
            vector[index] += weight * value
    return vector


def _mean_vector(vectors: list[list[float]]) -> list[float] | None:
    if not vectors:
        return None
    size = len(vectors[0])
    out = [0.0] * size
    for vector in vectors:
        for index, value in enumerate(vector[:size]):
            out[index] += value
    return [value / len(vectors) for value in out]


def _cosine(left: list[float], right: list[float]) -> float | None:
    if not left or not right or len(left) != len(right):
        return None
    dot = 0.0
    norm_left = 0.0
    norm_right = 0.0
    for a, b in zip(left, right, strict=False):
        dot += a * b
        norm_left += a * a
        norm_right += b * b
    if not norm_left or not norm_right:
        return None
    return dot / math.sqrt(norm_left * norm_right)


async def _embedding_map(session: AsyncSession, work_ids: list[int]) -> dict[int, list[float]]:
    rows = await works.get_works(session, work_ids)
    out: dict[int, list[float]] = {}
    for row in rows:
        if row.embedding is None:
            continue
        vector = row.embedding
        out[row.id] = list(vector) if not isinstance(vector, list) else vector
    return out


async def connector(
    session: AsyncSession,
    project_id: str,
    group_a: list[int],
    group_b: list[int],
    max_paths: int = 5,
) -> list[dict[str, Any]]:
    """Shortest citation paths bridging the two groups, breadth-first
    over the local graph in both edge directions (Inciteful's Literature
    Connector). Returns node id paths with the hop direction."""
    pairs = await projects.papers(session, project_id)
    known = {work.id for _p, work in pairs}
    group_a = [wid for wid in group_a if wid in known]
    group_b = [wid for wid in group_b if wid in known]
    if not group_a or not group_b:
        return []
    edges = await edges_service.edges_between(session, sorted(known))
    adjacency: dict[int, set[int]] = {}
    directed: dict[tuple[int, int], bool] = {}
    for edge in edges:
        adjacency.setdefault(edge.citing_id, set()).add(edge.cited_id)
        adjacency.setdefault(edge.cited_id, set()).add(edge.citing_id)
        directed[(edge.citing_id, edge.cited_id)] = True

    targets = set(group_b)
    start = set(group_a)
    if start & targets:
        return [{"path": [wid], "hops": []} for wid in sorted(start & targets)][:max_paths]

    parents: dict[int, set[int]] = {}
    frontier = deque(start)
    distance: dict[int, int] = dict.fromkeys(start, 0)
    found_at: int | None = None
    visited = 0
    while frontier and found_at is None and visited < CONNECTOR_NODE_CAP:
        node = frontier.popleft()
        visited += 1
        for neighbor in adjacency.get(node, ()):
            if neighbor in distance:
                if distance[neighbor] == distance[node] + 1:
                    parents.setdefault(neighbor, set()).add(node)
                continue
            distance[neighbor] = distance[node] + 1
            parents.setdefault(neighbor, set()).add(node)
            if neighbor in targets:
                found_at = distance[neighbor]
            frontier.append(neighbor)

    if found_at is None:
        return []

    ends = [wid for wid, dist in distance.items() if dist == found_at and wid in targets]
    paths: list[list[int]] = []

    def walk(node: int, suffix: list[int]) -> None:
        if len(paths) >= max_paths:
            return
        if node in start:
            paths.append([node, *suffix])
            return
        for parent in sorted(parents.get(node, ())):
            walk(parent, [node, *suffix])

    for end in sorted(ends):
        walk(end, [])

    out: list[dict[str, Any]] = []
    for path in paths[:max_paths]:
        hops = ["cites" if directed.get(pair) else "cited_by" for pair in pairwise(path)]
        out.append({"path": path, "hops": hops})
    return out
