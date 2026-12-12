"""Journal neighbourhood map (RESEARCH_FOLLOWUPS item 9): the focus
journal plus its nearest neighbours by embedding similarity and by
co-citation in UT citing works, in a VOSviewer-style small network.

Both signals reuse existing services: services/search/similar.py for the
embedding half and services/cited/cocitation.py for co-citation (its
focus query rides the cited_reference_facts index, ~130 ms measured on
the live store, and lands in the SWR facet cache). The layout is a
2-component PCA of the nodes' stored embeddings, computed per request —
linear algebra over ~20 vectors of 384 dims, so no precompute job and no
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

#: View box the PCA layout scales into, with room for node labels.
VIEW_W = 720.0
VIEW_H = 460.0
VIEW_PAD = 42.0


def _layout(vectors: np.ndarray) -> np.ndarray:
    """(n, 2) positions in the view box: mean-centre, project on the top
    two principal components, uniform-scale preserving shape."""
    centred = vectors - vectors.mean(axis=0)
    try:
        _, _, vt = np.linalg.svd(centred, full_matrices=False)
        pts = centred @ vt[:2].T
    except np.linalg.LinAlgError:
        # Degenerate input (e.g. all-identical vectors); any spread works.
        pts = centred[:, :2] if centred.shape[1] >= 2 else np.zeros((len(centred), 2))
    lo = pts.min(axis=0)
    span = np.maximum(pts.max(axis=0) - lo, 1e-9)
    scale = min((VIEW_W - 2 * VIEW_PAD) / span[0], (VIEW_H - 2 * VIEW_PAD) / span[1])
    return VIEW_PAD + (pts - lo) * scale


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
        similar = await similar_journals(session, issn_l, institution.id)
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

    # Focus edges, one per signal; node-node edges above the semantic
    # search similarity band, straight from the stored vectors.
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
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        sims = (mat / np.maximum(norms, 1e-12)) @ (mat / np.maximum(norms, 1e-12)).T
        issns = list(nodes)
        for i in range(len(issns)):
            for j in range(i + 1, len(issns)):
                if sims[i, j] >= EDGE_MIN_SIMILARITY:
                    edges.append(
                        {
                            "a": issns[i],
                            "b": issns[j],
                            "kind": "topic",
                            "weight": round(float(sims[i, j]), 4),
                        }
                    )

    return {"focus": focus_node, "nodes": neighbour_nodes, "edges": edges}
