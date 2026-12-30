import asyncio
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import CacheEpoch, Journal
from . import semantic_index
from .explain import explain_row
from .query import attach_apc_display, base_query

#: Similar-journal list sizes: the Twente/deal-cut lists are teasers, the
#: general list carries the full ten.
SIMILAR_FILTERED_LIMIT = 5
SIMILAR_ALL_LIMIT = 10
SIMILAR_SCOPES: tuple[str, ...] = ("institution", "deals", "all")

#: Semantic search distance cap. bge-small cosine distances have no knee
#: (they rise smoothly), so a sharp cutoff does not exist; 0.32 keeps
#: totals in the hundreds-to-thousands band across five probe queries,
#: measured 2026-11-13 on the live corpus (~177k vectors).
SEMANTIC_MAX_DISTANCE = 0.32
#: Result ceiling: a query with more matches than this within
#: SEMANTIC_MAX_DISTANCE reports the cap instead of the exact count, and
#: the ranking keeps the nearest. Probe-query totals sit well under it.
SEMANTIC_TOTAL_CAP = 2000
#: Paging-depth ceiling for the semantic-search cursor: a client-chosen
#: seven-figure offset would load thousands of rows per request on an
#: unauthenticated endpoint; the frontend pages a few dozen rows deep at
#: most.
SEMANTIC_MAX_OFFSET = 10_000


async def similar_journals(
    session: AsyncSession,
    issn_l: str,
    institution_id: int,
    *,
    inst_label: str | None = None,
    scopes: Sequence[str] = SIMILAR_SCOPES,
) -> dict[str, Any] | None:
    """Cutoff-passing similar-journal lists, nearest first in embedding
    space (cosine; jobs/embed_journals.py backfills the vectors):

    - "institution": journals with at least one known institution publication
    - "deals": journals covered by a publication deal
    - "all": unfiltered apart from the base cutoffs

    Falls back to shared-topic ranking (same requested lists) when the
    journal has no embedding yet. None when the journal itself is unknown.
    Shares base_query with both eligibility filters on, so the corpus cutoff,
    proceedings exclusion and recommendation eligibility (active, vouched
    for) apply.
    """
    scope_defs = {
        "institution": (lambda s: s.c.works > 0, SIMILAR_FILTERED_LIMIT),
        "deals": (lambda s: s.c.deal_covered.is_(True), SIMILAR_FILTERED_LIMIT),
        "all": (None, SIMILAR_ALL_LIMIT),
    }
    requested = tuple(dict.fromkeys(scopes))
    unknown = [key for key in requested if key not in scope_defs]
    if unknown:
        raise ValueError(f"unknown similar_journals scopes: {unknown!r}")

    epoch_sq = select(CacheEpoch.bumped_at).where(CacheEpoch.id == 1).scalar_subquery()
    self_row = (
        await session.execute(
            select(
                Journal.issn_l,
                Journal.topics,
                Journal.embedding,
                epoch_sq.label("epoch"),
            ).where(Journal.issn_l == issn_l.upper())
        )
    ).first()
    if self_row is None:
        return None

    out: dict[str, list[dict[str, Any]]] = {}
    # A zero embedding yields NaN cosine distances; fall through to topic ranking.
    degenerate = self_row.embedding is not None and not any(
        abs(float(x)) > 1e-12 for x in self_row.embedding
    )
    if self_row.embedding is not None and not degenerate:
        corpus = await semantic_index.get_corpus(
            session,
            institution_id=institution_id,
            active=True,
            vouched=True,
            epoch=self_row.epoch,
        )
        cuts = {key: (key, scope_defs[key][1]) for key in requested}
        ranked = await asyncio.to_thread(
            corpus.rank_cuts,
            self_row.embedding,
            cuts,
            exclude_issns=(self_row.issn_l,),
        )
        all_issns = list(
            dict.fromkeys(cand_issn for matches in ranked.values() for cand_issn, _dist in matches)
        )
        by_issn: dict[str, dict[str, Any]] = {}
        if all_issns:
            subq = base_query(institution_id=institution_id, active=True, vouched=True).subquery()
            rows = (await session.execute(select(subq).where(subq.c.issn_l.in_(all_issns)))).all()
            by_issn = {row.issn_l: dict(row._mapping) for row in rows}
        for key in requested:
            items: list[dict[str, Any]] = []
            for cand_issn, dist in ranked[key]:
                row_map = by_issn.get(cand_issn)
                if row_map is None:
                    # Left the corpus since it was built (a harvest in flight).
                    continue
                items.append(_similar_item_from_mapping(row_map, dist=dist, inst_label=inst_label))
            out[key] = items
        return out

    names = [t["display_name"] for t in (self_row.topics or []) if t.get("display_name")]
    if not names:
        return {key: [] for key in requested}
    elems = func.jsonb_array_elements(Journal.topics).table_valued("value")
    shared = (
        select(func.count())
        .select_from(elems)
        .where(elems.c.value.op("->>")("display_name").in_(names))
        .scalar_subquery()
        .label("shared_topics")
    )
    for key in requested:
        cond, limit = scope_defs[key]
        subq = (
            base_query(institution_id=institution_id, active=True, vouched=True)
            .add_columns(shared)
            .where(Journal.issn_l != self_row.issn_l, shared > 0)
            .subquery()
        )
        outer = select(subq).order_by(
            subq.c.shared_topics.desc(),
            subq.c.issn_l.asc(),
        )
        if cond is not None:
            outer = outer.where(cond(subq))
        rows = (await session.execute(outer.limit(limit))).all()
        out[key] = [_similar_item(row, embedding=False, inst_label=inst_label) for row in rows]
    return out


def _similar_item_from_mapping(
    row_map: dict[str, Any], *, dist: float, inst_label: str | None = None
) -> dict[str, Any]:
    item = dict(row_map)
    item.pop("rank", None)
    item["similarity"] = round(1.0 - dist, 4)
    item["shared_topics"] = 0
    item["why"] = explain_row(
        item,
        similarity=item.get("similarity"),
        shared_topics=0,
        inst_label=inst_label,
    )
    return item


def _similar_item(row: Any, *, embedding: bool, inst_label: str | None = None) -> dict[str, Any]:
    item = dict(row._mapping)
    item.pop("rank", None)
    if embedding:
        item["similarity"] = round(1.0 - item.pop("dist"), 4)
        item["shared_topics"] = 0
    item["why"] = explain_row(
        item,
        similarity=item.get("similarity"),
        shared_topics=int(item.get("shared_topics") or 0),
        inst_label=inst_label,
    )
    return item


async def semantic_search(
    session: AsyncSession,
    q: str,
    institution_id: int,
    limit: int = 40,
    cursor: str | None = None,
    active: bool = True,
    vouched: bool = True,
    inst_label: str | None = None,
) -> dict[str, Any]:
    """Free-text "find journals like this description": encode the query with
    the embedding model (fastembed ONNX, CPU) and rank the institution's
    corpus (semantic_index.py) by cosine distance. The corpus is
    base_query's journals, so the cutoffs and the proceedings exclusion
    apply; journals without a stored vector are absent. total counts
    journals within the semantic range (SEMANTIC_MAX_DISTANCE), capped at
    SEMANTIC_TOTAL_CAP. Response rows match search_journals items so
    the frontend table renders them unchanged.

    The (distance, issn_l) order is deterministic for a fixed query and
    embedding set, so paging is a plain decimal offset into it — the cursor
    is only meaningful for the query that produced it, the same contract the
    frontend already honors by resetting on filter/query changes."""
    from ..embeddings import encode_query

    offset = 0
    if cursor is not None:
        if not cursor.isdigit():
            raise ValueError("invalid cursor")
        offset = int(cursor)
        if offset > SEMANTIC_MAX_OFFSET:
            raise ValueError(f"cursor offset beyond {SEMANTIC_MAX_OFFSET}")

    # ONNX inference (and the lazy ~130 MB model load) would stall the event
    # loop for every other request; run it in a worker thread.
    query_vec = await asyncio.to_thread(encode_query, q)
    corpus = await semantic_index.get_corpus(
        session, institution_id=institution_id, active=active, vouched=vouched
    )
    ranked = await asyncio.to_thread(
        corpus.rank, query_vec, SEMANTIC_MAX_DISTANCE, SEMANTIC_TOTAL_CAP
    )
    total = len(ranked[0])
    paged = list(zip(*ranked, strict=True))[offset : offset + limit + 1]
    has_more = len(paged) > limit
    paged = paged[:limit]
    items = []
    if paged:
        subq = base_query(institution_id=institution_id, active=active, vouched=vouched).subquery()
        rows = await session.execute(
            select(subq).where(subq.c.issn_l.in_([issn_l for issn_l, _ in paged]))
        )
        by_issn = {row.issn_l: dict(row._mapping) for row in rows}
        for issn_l, dist in paged:
            item = by_issn.get(issn_l)
            if item is None:
                # Left the corpus since it was built (a harvest in flight).
                continue
            item.pop("rank", None)
            item["why"] = explain_row(
                item,
                similarity=round(1.0 - dist, 4),
                query=q,
                inst_label=inst_label,
            )
            items.append(item)
    if items:
        await attach_apc_display(session, items)
    return {
        "items": items,
        "total": total,
        "next_cursor": str(offset + limit) if has_more else None,
    }
