"""Journal neighbourhood map (RESEARCH_FOLLOWUPS item 9): the focus
journal plus its nearest neighbours by embedding similarity and by
co-citation in UT citing works, in a VOSviewer-style small network.

Both signals reuse existing services: services/search/similar.py for the
embedding half and services/cited/cocitation.py for co-citation (its
focus query rides the cited_reference_facts index, ~130 ms measured on
the live store, and lands in the SWR facet cache). The layout is a
radial view around the focus, computed per request from the nodes'
stored embeddings (~20 vectors of 384 dims), so no precompute job and no
schema changes. Journals without cited-reference data still get the
topic-only map; a journal with neither signal returns None (the section
stays hidden)."""

from typing import Any

import numpy as np
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Institution, Journal, JournalFlags
from .cited.cocitation import cocitation as cited_cocitation
from .cited.filters import CitedFilters, resolve_citing_years
from .search.similar import SEMANTIC_MAX_DISTANCE, similar_journals

#: Neighbour caps per signal. The map is a teaser, not a full list.
TOPIC_NODES = 12
COCITATION_NODES = 12
#: Node-node edge cutoff, the same similarity band semantic search
#: treats as a match (1 - SEMANTIC_MAX_DISTANCE).
EDGE_MIN_SIMILARITY = round(1.0 - SEMANTIC_MAX_DISTANCE, 4)
#: Node-node edges kept per node (its strongest ones). Every pair above
#: the band made a near-complete graph that hid the structure.
NODE_EDGES = 2

#: View box the layout fills. The outer ring leaves room at the sides
#: for labels, which the frontend draws outward from each circle.
VIEW_W = 720.0
VIEW_H = 460.0
RING_X = 190.0
RING_Y = 185.0
#: Innermost ring as a fraction of the outer ring, so the closest
#: neighbours stay clear of the focus circle.
RING_INNER = 0.4


def _layout(vectors: np.ndarray) -> np.ndarray:
    """(n, 2) positions in the view box, row 0 being the focus. The focus
    sits at the centre. A neighbour's distance from it grows with its
    embedding distance to the focus: half min-max value, half rank, so
    the order stays exact while a few far outliers cannot squeeze the
    rest onto the inner rings. Its direction follows the angle of its
    point on the neighbours' first two principal components, spaced
    evenly by rank: topical groups keep their side of the map without
    piling onto one another."""
    unit = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)
    out = np.empty((len(unit), 2))
    out[0] = (VIEW_W / 2, VIEW_H / 2)
    rest = unit[1:]
    if not len(rest):
        return out
    dist = 1.0 - rest @ unit[0]
    span = dist.max() - dist.min()
    scaled = (dist - dist.min()) / span if span > 1e-9 else np.full(len(rest), 0.5)
    rank = np.argsort(np.argsort(dist, kind="stable")) / max(len(rest) - 1, 1)
    scaled = (scaled + rank) / 2
    ring = RING_INNER + (1.0 - RING_INNER) * scaled
    centred = rest - rest.mean(axis=0)
    try:
        _, _, vt = np.linalg.svd(centred, full_matrices=False)
        pc = centred @ vt[:2].T
    except np.linalg.LinAlgError:
        pc = np.zeros((len(rest), 2))
    if pc.shape[1] < 2:
        pc = np.pad(pc, ((0, 0), (0, 2 - pc.shape[1])))
    order = np.argsort(np.arctan2(pc[:, 1], pc[:, 0]), kind="stable")
    angle = np.empty(len(rest))
    angle[order] = -np.pi / 2 + np.arange(len(rest)) * 2 * np.pi / len(rest)
    out[1:, 0] = VIEW_W / 2 + RING_X * ring * np.cos(angle)
    out[1:, 1] = VIEW_H / 2 + RING_Y * ring * np.sin(angle)
    return out


def _field(topics: Any) -> str | None:
    """Cluster label: the primary topic's OpenAlex subfield (the harvest
    stores subfield labels, coarser and stabler than topic names)."""
    if not topics:
        return None
    first = topics[0] or {}
    return first.get("subfield") or first.get("display_name")


async def journal_neighbourhood(
    session: AsyncSession, institution: Institution, issn_l: str
) -> dict[str, Any] | None:
    """The neighbourhood-map payload for one journal, or None when the
    journal is unknown or has neither embedding neighbours nor co-cited
    journals."""
    co = await cited_cocitation(
        session,
        institution,
        CitedFilters(year_range=resolve_citing_years(None, partial=False)),
        focus=issn_l,
        measure="works",
        limit=COCITATION_NODES,
    )

    # Topic neighbours: the cited view already annotates its embedding
    # list, so reuse it when present; otherwise ask similar_journals
    # directly (topic-only map, the no-cited-data case).
    if co is not None and co.embedding:
        topic_items: list[dict[str, Any]] = [r.model_dump() for r in co.embedding]
    else:
        similar = await similar_journals(session, issn_l, institution.id, scopes=("all",))
        topic_items = list((similar or {}).get("all", []))

    co_rows = {r.issn_l: r for r in (co.rows if co is not None else []) if r.issn_l}
    if not topic_items and not co_rows:
        return None

    nodes: dict[str, dict[str, Any]] = {}
    for t in topic_items[:TOPIC_NODES]:
        issn = t.get("issn_l")
        if not issn or issn == issn_l:
            continue
        nodes[issn] = {
            "issn_l": issn,
            "title": t.get("name") or t.get("title"),
            "similarity": t.get("similarity"),
            "shared_topics": int(t.get("shared_topics") or 0),
        }
    for issn, row in co_rows.items():
        if issn == issn_l:
            continue
        node = nodes.setdefault(
            issn,
            {"issn_l": issn, "title": row.name, "similarity": None, "shared_topics": 0},
        )
        node["co_citing_works"] = row.co_citing_works
        node["co_cosine"] = row.cosine
    if not nodes:
        return None

    # Journal catalogue facts: title, cluster field, works count, and the
    # embedding every node needs for the layout. Nodes without a stored
    # vector (co-cited sources outside the journal catalogue) drop out.
    rows = (
        await session.execute(
            select(
                Journal.issn_l,
                Journal.title,
                Journal.topics,
                Journal.embedding,
                JournalFlags.works_count,
            )
            .outerjoin(
                JournalFlags,
                and_(
                    JournalFlags.issn_l == Journal.issn_l,
                    JournalFlags.institution_id == institution.id,
                ),
            )
            .where(Journal.issn_l.in_([issn_l, *nodes]))
        )
    ).all()
    info: dict[str, dict[str, Any]] = {
        r.issn_l: {
            "title": r.title,
            "field": _field(r.topics),
            "works": int(r.works_count or 0),
            "vector": np.asarray(r.embedding, dtype=float),
        }
        for r in rows
        if r.embedding is not None
    }
    if issn_l not in info:
        return None
    nodes = {issn: n for issn, n in nodes.items() if issn in info}
    if not nodes:
        return None

    ordered = [issn_l, *nodes]
    pts = _layout(np.stack([info[issn]["vector"] for issn in ordered]))
    positions = dict(zip(ordered, pts.tolist(), strict=True))

    def _node(issn: str, n: dict[str, Any]) -> dict[str, Any]:
        via = [
            signal
            for signal, present in (
                ("topic", n.get("similarity") is not None),
                ("cocitation", n.get("co_citing_works") is not None),
            )
            if present
        ]
        return {
            "issn_l": issn,
            "title": info[issn]["title"] or n.get("title"),
            "works": info[issn]["works"],
            "field": info[issn]["field"],
            "x": round(positions[issn][0], 1),
            "y": round(positions[issn][1], 1),
            "similarity": n.get("similarity"),
            "shared_topics": n.get("shared_topics", 0),
            "co_citing_works": n.get("co_citing_works"),
            "co_cosine": n.get("co_cosine"),
            "via": via,
        }

    focus_node = _node(issn_l, {})
    neighbour_nodes = [_node(issn, n) for issn, n in nodes.items()]

    # Focus edges, one per signal; node-node edges are each node's
    # strongest topic links within the semantic search similarity band.
    edges: list[dict[str, Any]] = []
    for issn, n in nodes.items():
        if n.get("similarity") is not None:
            edges.append(
                {"a": issn_l, "b": issn, "kind": "topic", "weight": round(n["similarity"], 4)}
            )
        if n.get("co_citing_works") is not None:
            edges.append(
                {
                    "a": issn_l,
                    "b": issn,
                    "kind": "cocitation",
                    "weight": round(n["co_cosine"] or 0.0, 4),
                }
            )
    if len(nodes) > 1:
        mat = np.stack([info[issn]["vector"] for issn in nodes])
        unit = mat / np.maximum(np.linalg.norm(mat, axis=1, keepdims=True), 1e-12)
        sims = unit @ unit.T
        np.fill_diagonal(sims, -1.0)
        issns = list(nodes)
        pairs = {
            (min(i, j), max(i, j))
            for i in range(len(issns))
            for j in np.argsort(-sims[i])[:NODE_EDGES].tolist()
            if sims[i, j] >= EDGE_MIN_SIMILARITY
        }
        for i, j in sorted(pairs):
            edges.append(
                {
                    "a": issns[i],
                    "b": issns[j],
                    "kind": "topic",
                    "weight": round(float(sims[i, j]), 4),
                }
            )

    return {"focus": focus_node, "nodes": neighbour_nodes, "edges": edges}
