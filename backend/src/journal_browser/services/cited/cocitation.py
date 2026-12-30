"""Co-citation: which journals are cited together with a focus journal
by UT works (Marco's method), the focus picker search, and the journal
pair matrix in long form. Query shape measured on the live 2023-2025
facts table (2026-12-04): the pairs query runs ~130 ms for an ISSN
focus via ix_cited_reference_facts_inst_journal and ~210 ms for a
source-id focus, the per-source aggregates ~150 ms — well inside the
one-second budget for a large focus."""

import math
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Response
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...identifiers import normalize_issn_l
from ...models import (
    CitedWork,
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    Journal,
    OpenalexPublisher,
    ReadDeal,
)
from ...queries import cache_epoch
from ...schemas.cited import CitedCocitationResponse, CitedCocitationSearchResponse
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_build
from ..concurrency import together
from ..csv_export import csv_cells, csv_response
from ..deal_coverage import dj_scope
from ..export_cache import export_hit, export_keep, export_key
from ..search.similar import similar_journals
from .common import _F, csv_filename
from .filters import CitedFilters, conditions

#: The long-form matrix's source cap.
TOP_MAX = 500

_OVERLAP_K = 10


def _focus_ids(focus: str) -> tuple[str | None, str | None]:
    """(source_id, issn_l) of a focus given as an S-id or an ISSN."""
    value = focus.strip()
    if value.upper().startswith("S") and value[1:].isdigit():
        return value, None
    issn = normalize_issn_l(value)
    if issn:
        return None, issn
    return (value if value.upper().startswith("S") else None), None


def _pairs_stmt(
    institution: Institution, filters: CitedFilters, focus_sid: str | None, focus_issn: str | None
) -> Any:
    """Per co-cited source: distinct co-citing works and reference-pair
    counts. The focus-side subquery is small (one journal's facts), so
    the join into the facts table rides the facts primary key."""
    focus_cond = (
        _F.source_id == focus_sid if focus_sid is not None else _F.journal_issn_l == focus_issn
    )
    exclude_cond = (
        _F.source_id != focus_sid if focus_sid is not None else _F.journal_issn_l != focus_issn
    )
    fw = (
        select(_F.pure_uuid, func.count().label("f_n"))
        .where(*conditions(institution, filters), focus_cond)
        .group_by(_F.pure_uuid)
        .subquery()
    )
    pairs = (
        select(
            _F.source_id,
            fw.c.f_n,
            _F.pure_uuid,
            func.count().label("o_n"),
        )
        .select_from(_F)
        .join(fw, fw.c.pure_uuid == _F.pure_uuid)
        .where(
            *conditions(institution, filters),
            exclude_cond,
            _F.source_id.is_not(None),
        )
        .group_by(_F.source_id, fw.c.f_n, _F.pure_uuid)
        .subquery()
    )
    return select(
        pairs.c.source_id,
        func.count().label("co_works"),
        func.coalesce(func.sum(pairs.c.f_n * pairs.c.o_n), 0).label("co_refs"),
    ).group_by(pairs.c.source_id)


async def cocitation(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    focus: str,
    measure: str,
    limit: int,
) -> CitedCocitationResponse | None:
    """Co-cited journals for one focus source, with cosine, jaccard and
    share-of-focus, the embedding-based similar journals annotated with
    their co-citation ranks, and the top-10 overlap of both lists."""
    focus_sid, focus_issn = _focus_ids(focus)
    if focus_sid is None and focus_issn is None:
        return None

    epoch = await cache_epoch(session)
    key = ("cited_cocitation_doc", institution.id, filters, focus, measure, limit, epoch)

    async def _build() -> CitedCocitationResponse | None:
        conds = conditions(institution, filters)
        focus_cond = (
            _F.source_id == focus_sid if focus_sid is not None else _F.journal_issn_l == focus_issn
        )

        async def _q_stats(own: AsyncSession) -> Any:
            return (
                await own.execute(
                    select(
                        func.count(distinct(_F.pure_uuid)),
                        func.count(),
                        func.min(_F.source_id),
                        func.min(_F.journal_issn_l),
                        func.min(_F.top_publisher_id),
                    ).where(*conds, focus_cond)
                )
            ).one()

        async def _q_pairs(own: AsyncSession) -> list[Any]:
            return list(
                (await own.execute(_pairs_stmt(institution, filters, focus_sid, focus_issn))).all()
            )

        # Both queries are focus-scoped and ride the (institution, source_id)
        # index; run them concurrently.
        focus_stats_row, co_rows = await together(session, [_q_stats, _q_pairs])
        focus_works = int(focus_stats_row[0] or 0)
        focus_refs = int(focus_stats_row[1] or 0)
        f_sid = focus_sid or focus_stats_row[2]
        f_issn = focus_issn or focus_stats_row[3]
        f_pid = focus_stats_row[4]
        if focus_works == 0:
            return None

        # Denominators (citing works per source, ISSN, type, read deal) come
        # from the cached per-filter source list instead of a second full
        # facts aggregation per request.
        sources = await cocitation_sources(session, institution, filters)
        other = {
            row["source_id"]: (
                row["citing_works"],
                row["issn_l"],
                row.get("source_type"),
                row.get("read_deal_id"),
            )
            for row in sources
        }

        page: list[dict[str, Any]] = []
        for sid, co_works, co_refs in co_rows:
            stats = other.get(sid)
            if stats is None:
                continue
            other_works = int(stats[0])
            if measure == "references":
                co = int(co_refs)
                o_works = focus_refs
            else:
                co = int(co_works)
                o_works = focus_works
            cosine = co / math.sqrt(o_works * other_works) if o_works and other_works else 0.0
            union = focus_works + other_works - int(co_works)
            page.append(
                {
                    "source_id": sid,
                    "issn_l": stats[1],
                    "source_type": stats[2],
                    "read_deal_id": stats[3],
                    "co_citing_works": int(co_works),
                    "citing_works": other_works,
                    "cosine": cosine,
                    "jaccard": (int(co_works) / union) if union else 0.0,
                    "share_of_focus": int(co_works) / focus_works,
                }
            )
        page.sort(key=lambda r: (-r["co_citing_works"], -r["cosine"], r["source_id"]))
        page = page[:limit]

        # The focus itself may sit outside the returned page but still needs
        # its name and publisher resolved.
        page_sids = ([f_sid] if f_sid else []) + [r["source_id"] for r in page]
        names, publisher_names, pub_display = await _page_names(session, page_sids, sources)
        deal_issns = await _dealt_issns(
            session, institution, [i for i in (r["issn_l"] for r in page) if i]
        )
        read_names = (
            {
                row[0]: row[1]
                for row in await session.execute(
                    select(ReadDeal.id, ReadDeal.name).where(
                        ReadDeal.id.in_({r["read_deal_id"] for r in page if r["read_deal_id"]})
                    )
                )
            }
            if any(r["read_deal_id"] for r in page)
            else {}
        )
        focus_publisher = pub_display.get(f_pid) if f_pid else None

        rows = []
        for r in page:
            jn = names.get(r["source_id"], (None, None))
            rows.append(
                {
                    "source_id": r["source_id"],
                    "issn_l": jn[1] or r["issn_l"],
                    "name": jn[0],
                    "publisher_name": publisher_names.get(r["source_id"]),
                    "source_type": r["source_type"],
                    "co_citing_works": r["co_citing_works"],
                    "citing_works": r["citing_works"],
                    "cosine": round(r["cosine"], 6),
                    "jaccard": round(r["jaccard"], 6),
                    "share_of_focus": round(r["share_of_focus"], 6),
                    "in_publishing_deal": bool(r["issn_l"] and r["issn_l"] in deal_issns),
                    "read_access": read_names.get(r["read_deal_id"]),
                }
            )

        embedding: list[dict[str, Any]] | None = None
        overlap: dict[str, Any] | None = None

        def _issn(value: Any) -> str | None:
            return normalize_issn_l(value) if value else None

        co_rank = {
            _issn(r["issn_l"]): (i, r["co_citing_works"])
            for i, r in enumerate(rows, 1)
            if r["issn_l"]
        }
        if f_issn:
            journal_row = (
                await session.execute(select(Journal.issn_l).where(Journal.issn_l == f_issn))
            ).first()
            if journal_row is not None:
                similar = await similar_journals(session, f_issn, institution.id, scopes=("all",))
                embedding = list((similar or {}).get("all", []))
                for item in embedding:
                    # similar_journals items carry the journal under "title".
                    item["name"] = item.get("title")
                    rank_co = co_rank.get(_issn(item.get("issn_l")))
                    item["cocitation_rank"] = rank_co[0] if rank_co else None
                    item["co_citing_works"] = rank_co[1] if rank_co else None
                emb_issns = {
                    _issn(i.get("issn_l")) for i in embedding[:_OVERLAP_K] if i.get("issn_l")
                }
                coc_issns = {_issn(r["issn_l"]) for r in rows[:_OVERLAP_K] if r["issn_l"]}
                emb_issns.discard(None)
                coc_issns.discard(None)
                shared = len(emb_issns & coc_issns)
                denom = 2 * _OVERLAP_K - shared
                overlap = {
                    "k": _OVERLAP_K,
                    "shared": shared,
                    "jaccard_at_k": round(shared / denom, 4) if denom else 0.0,
                }

        return CitedCocitationResponse.model_validate(
            {
                "focus": {
                    "source_id": f_sid,
                    "issn_l": f_issn,
                    "name": names.get(f_sid, (None, None))[0] if f_sid else None,
                    "publisher": focus_publisher,
                    "citing_works": focus_works,
                    "references": focus_refs,
                },
                "measure": measure,
                "rows": rows,
                "embedding": embedding,
                "overlap": overlap,
            }
        )

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


async def _page_names(
    session: AsyncSession, sids: list[str], sources: list[dict[str, Any]]
) -> tuple[
    dict[str, tuple[str | None, str | None]],
    dict[str, str | None],
    dict[str, str | None],
]:
    """(source_id -> (title, issn_l), source_id -> top publisher display
    name) for a page of sources: canonical journal titles first, the
    cited_works source name as fallback. The fallback comes from the
    cached cocitation_sources rows: a facts query by source_id alone fits
    no index and read the whole 1.5 GB table on every journal page."""
    if not sids:
        return {}, {}, {}
    journal_names = {
        row[0]: (row[1], row[2])
        for row in await session.execute(
            select(Journal.openalex_id, Journal.title, Journal.issn_l).where(
                Journal.openalex_id.in_(sids)
            )
        )
    }
    wanted = set(sids)
    fallback = {
        row["source_id"]: (row["name"], row["top_publisher_id"], row["issn_l"])
        for row in sources
        if row["source_id"] in wanted
    }
    names = {
        sid: (
            (journal_names[sid][0] if sid in journal_names else fallback.get(sid, (None,))[0]),
            journal_names[sid][1]
            if sid in journal_names
            else fallback.get(sid, (None, None, None))[2],
        )
        for sid in sids
    }
    pids = {v[1] for v in fallback.values() if v[1]}
    pub_names = (
        {
            row[0]: row[1]
            for row in await session.execute(
                select(OpenalexPublisher.openalex_id, OpenalexPublisher.display_name).where(
                    OpenalexPublisher.openalex_id.in_(pids)
                )
            )
        }
        if pids
        else {}
    )
    publisher_names = {sid: pub_names.get(v[1]) for sid, v in fallback.items() if sid and v[1]}
    return names, publisher_names, pub_names


async def _dealt_issns(
    session: AsyncSession, institution: Institution, issns: list[str]
) -> set[str]:
    """ISSN-Ls of the page covered by a current publishing deal of the
    institution (same deal_journals semantics as the journal list)."""
    issns = [i for i in issns if i]
    if not issns:
        return set()
    rows = await session.execute(
        select(DealJournal.issn_l)
        .join(Deal, Deal.id == DealJournal.deal_id)
        .join(DealInstitution, DealInstitution.deal_id == Deal.id)
        .where(
            Deal.status == "current",
            DealJournal.excluded.is_(False),
            DealJournal.issn_l.is_not(None),
            DealInstitution.institution_id == institution.id,
            dj_scope(institution.id),
            DealJournal.issn_l.in_(issns),
        )
    )
    return {row[0] for row in rows if row[0] is not None}


async def cocitation_sources(
    session: AsyncSession, institution: Institution, filters: CitedFilters
) -> list[dict[str, Any]]:
    """Every cited source within the filters: source_id, issn_l, name
    (canonical journal title, cited_works source name as fallback) and
    citing_works. One hash-aggregated pass over the facts plus journal
    and cited_works lookups; kept in the SWR cache per filter set so the
    picker filters it in memory per keystroke."""
    epoch = await cache_epoch(session)
    key = ("cited_cocitation_source_rows", institution.id, filters, epoch)

    async def _build() -> list[dict[str, Any]]:
        conds = conditions(institution, filters)
        return [
            {
                "source_id": row[0],
                "issn_l": row[1],
                "name": row[2] or row[3],
                "citing_works": int(row[4]),
                "source_type": row[5],
                "read_deal_id": row[6],
                "top_publisher_id": row[7],
            }
            for row in await session.execute(
                select(
                    _F.source_id,
                    func.min(_F.journal_issn_l),
                    func.min(Journal.title),
                    func.min(CitedWork.source_name),
                    func.count(distinct(_F.pure_uuid)),
                    func.min(_F.source_type),
                    func.min(_F.read_deal_id),
                    func.min(_F.top_publisher_id),
                )
                .select_from(_F)
                .outerjoin(Journal, Journal.openalex_id == _F.source_id)
                .outerjoin(CitedWork, CitedWork.w_id == _F.cited_w_id)
                .where(*conds, _F.source_id.is_not(None))
                .group_by(_F.source_id)
            )
        ]

    return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)


async def cocitation_search(
    session: AsyncSession, institution: Institution, filters: CitedFilters, q: str
) -> CitedCocitationSearchResponse:
    """Up to 20 cited sources matching a name or ISSN substring, with
    their citing-work counts inside the filters. The full source list is
    cached per filter set; per keystroke this only filters it in memory."""
    q = q.strip().lower()
    if not q:
        return CitedCocitationSearchResponse(rows=[])
    sources = await cocitation_sources(session, institution, filters)
    matched = [
        row for row in sources if q in (row["name"] or "").lower() or q in (row["issn_l"] or "")
    ]
    matched.sort(key=lambda row: (-row["citing_works"], row["source_id"]))
    return CitedCocitationSearchResponse(rows=matched[:20])


async def cocitation_pairs(
    session: AsyncSession, institution: Institution, filters: CitedFilters, top: int
) -> list[dict[str, Any]]:
    """The journal pair matrix in long form: every pair of the top `top`
    most-cited sources within the filters with its co-citing works and
    cosine, most-cited pair first."""
    conds = conditions(institution, filters)
    top_sq = (
        select(
            _F.source_id,
            func.count().label("refs"),
            func.count(distinct(_F.pure_uuid)).label("works"),
        )
        .where(*conds, _F.source_id.is_not(None))
        .group_by(_F.source_id)
        .order_by(func.count().desc(), _F.source_id.asc())
        .limit(top)
        .subquery()
    )
    works_of = {
        row[0]: int(row[2])
        for row in await session.execute(select(top_sq.c.source_id, top_sq.c.refs, top_sq.c.works))
    }
    if len(works_of) < 2:
        return []

    # One (work, source) pair per row before the self-join: 540k facts
    # collapse to ~46k distinct pairs, which turns the 1.3 s sort into a
    # small hash join.
    edge = (
        select(_F.pure_uuid, _F.source_id)
        .where(*conds, _F.source_id.in_(works_of))
        .distinct()
        .subquery()
    )
    a = edge.alias("a")
    b = edge.alias("b")
    pair_rows = list(
        (
            await session.execute(
                select(
                    a.c.source_id,
                    b.c.source_id,
                    func.count(distinct(a.c.pure_uuid)),
                )
                .select_from(a)
                .join(b, b.c.pure_uuid == a.c.pure_uuid)
                .where(a.c.source_id < b.c.source_id)
                .group_by(a.c.source_id, b.c.source_id)
                .order_by(func.count(distinct(a.c.pure_uuid)).desc(), a.c.source_id, b.c.source_id)
            )
        ).all()
    )

    sids = sorted(works_of)
    names, _publisher_names, _pub_display = await _page_names(
        session, sids, await cocitation_sources(session, institution, filters)
    )
    out = []
    for sid_a, sid_b, co in pair_rows:
        works_a, works_b = works_of[sid_a], works_of[sid_b]
        cosine = int(co) / math.sqrt(works_a * works_b) if works_a and works_b else 0.0
        out.append(
            {
                "source_a": sid_a,
                "source_b": sid_b,
                "name_a": names.get(sid_a, (None, None))[0],
                "name_b": names.get(sid_b, (None, None))[0],
                "issn_l_a": names.get(sid_a, (None, None))[1],
                "issn_l_b": names.get(sid_b, (None, None))[1],
                "co_citing_works": int(co),
                "cosine": round(cosine, 6),
            }
        )
    return out


_COCITATION_CSV_FIELDS = [
    "source_a",
    "source_b",
    "name_a",
    "name_b",
    "issn_l_a",
    "issn_l_b",
    "co_citing_works",
    "cosine",
]


async def cocitation_csv(
    session: AsyncSession,
    institution: Institution,
    filters: CitedFilters,
    *,
    top: int,
) -> Response:
    """The pair matrix as CSV, kept as a file after the first download."""
    key = await export_key(session, "cited-cocitation", institution.id, filters, top)
    kept = await export_hit(key, csv_filename(institution, "cited-cocitation"))
    if kept is not None:
        return kept
    rows = await cocitation_pairs(session, institution, filters, top)

    async def _lines() -> AsyncIterator[list[str]]:
        for r in rows:
            yield csv_cells([r[f] for f in _COCITATION_CSV_FIELDS])

    return export_keep(
        key,
        csv_response(
            csv_filename(institution, "cited-cocitation"), _lines(), _COCITATION_CSV_FIELDS
        ),
    )
