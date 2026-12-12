"""Publisher browsing: browsable journals aggregated per canonical publisher.

Mirror of the journal/author surfaces: the browsable cutoffs are the same
predicates as search.base_query (type='journal', works_window_plus > 3 —
the journal's own OpenAlex works in the window, not the institution's —
not browse_excluded, not admin-ignored). The
grouping key is COALESCE(NULLIF(publisher_canonical, ''), publisher_name)
— the OpenAlex lineage root resolved by jobs/harvest_publishers.py, so
sub-brands group under their root publisher; rows without a canonical
group by publisher_name as before.

Per request the service reads one cached snapshot per institution: a
single SQL statement aggregates the browsable join per publisher (counts,
quartiles, APC range) and explodes the topics jsonb into works-weighted
topic mass (harvest.authors.topic_mass semantics) plus the topic label
set. Filters, sorting and pagination then run in Python over the snapshot,
and so do the drop-own-dimension facets (facets module), cached per filter
set in the search's facet cache (_facets). The snapshot lives 24 hours, like
every list snapshot. An active publication-year range serves a separately
cached snapshot whose works counts swap to the year-scoped pure_canon stats
sums (search.base_query convention).
"""

import asyncio
import warnings
from typing import Any

from sqlalchemy import Numeric, and_, case, func, or_, select, text
from sqlalchemy import exc as sa_exc
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import (
    Deal,
    DealInstitution,
    DealJournal,
    Institution,
    InstitutionWorksStats,
    JiscPublisher,
    Journal,
    JournalFlags,
    Publisher,
)
from ..queries import cache_epoch
from ..schemas import DealOut
from .authorship import (
    chapter_rollup,
    venue_authorship,
    venue_gap_predicate,
    venue_openalex_only,
    venue_openalex_only_counts,
)
from .cache import (
    FACET_CACHE,
    SNAPSHOT_CACHE,
    SNAPSHOT_TTL,
    SWR_CACHE,
    cache_fetch,
    cache_put,
    digest,
    swr_fetch,
    swr_put,
    swr_schedule,
)
from .concurrency import together
from .deal_coverage import deal_institution_join, dj_scope
from .detail_enrichment import ai_policy_for_host
from .facets import (
    PublisherRow,
    passes,
    publisher_facets,
    publisher_predicates,
    publisher_topic_facet,
)
from .search import (
    APC_PRICE_EURO,
    APC_SHOWN,
    OA_TYPES,
    attach_apc_display,
    base_query,
    oa_type_case,
    sort_order,
)
from .works_query import yearly_works

DEFAULT_LIMIT = 20
MAX_LIMIT = 100
JOURNAL_CAP = 200
DEAL_DISCREPANCY_CAP = 10
TOPIC_FACET_LIMIT = 10
TOPICS_PER_ITEM = 3
TOPICS_PER_DETAIL = 5

QUARTILES = ("Q1", "Q2", "Q3", "Q4")
SIZE_BUCKETS = ("1", "2-4", "5-9", "10+")
SORT_KEYS = ("relevance", "name", "journals", "works", "deals", "apc")


def grouping_key() -> Any:
    """Publisher grouping key: canonical when set, else publisher_name."""
    return func.coalesce(func.nullif(Journal.publisher_canonical, ""), Journal.publisher_name)


def _snapshot_query(institution_id: int, years: tuple[int, int] | None = None) -> Any:
    """One statement: browsable join -> per-publisher aggregates + topic
    mass (count-share weighted per journal, topic_mass semantics) + topic
    label set, all over the same rows CTE.

    An explicit publication-year range (clamped by the caller) swaps the
    denormalized per-journal works count for a year-scoped SUM over
    institution_works_stats (same pure_canon-only population the flags
    column mirrors, LEFT JOIN -> 0 without rows), like search.base_query.
    The corpus cutoff (works_window_plus) and every journal attribute stay
    unfiltered; everything downstream of `works` (n_works, works sort,
    has_works facet, topic weighting) flows from the swap."""
    J, F = Journal, JournalFlags
    ignored = get_settings().ignored_issns
    # Year-scoped per-journal works; journals without in-range stats rows
    # keep their zero (outer join), matching the denormalized column.
    yearly = None
    if years is not None:
        yearly = (
            select(
                InstitutionWorksStats.issn_l.label("issn_l"),
                func.sum(InstitutionWorksStats.works_count).label("works_count"),
            )
            .where(
                InstitutionWorksStats.institution_id == institution_id,
                InstitutionWorksStats.source == "pure_canon",
                InstitutionWorksStats.year >= years[0],
                InstitutionWorksStats.year <= years[1],
            )
            .group_by(InstitutionWorksStats.issn_l)
            .subquery()
        )
    works = (
        func.coalesce(yearly.c.works_count, 0).label("works")
        if yearly is not None
        else F.works_count.label("works")
    )
    query = select(
        J.issn_l,
        grouping_key().label("name"),
        J.publisher_name.label("member"),
        works,
        F.deal_covered.label("deal_covered"),
        oa_type_case(F.deal_covered, F.openaire_diamond).label("oa_type"),
        J.latest_quartile.label("quartile"),
        APC_SHOWN.label("apc_any"),
        APC_PRICE_EURO.label("apc_euro"),
        J.topics,
    ).join(F, (F.institution_id == institution_id) & (F.issn_l == J.issn_l))
    if yearly is not None:
        query = query.outerjoin(yearly, yearly.c.issn_l == J.issn_l)
    rows = query.where(
        # Browsable cutoffs mirror search.base_query (owner decision
        # 2026-11-04): journals above the window cutoff, plus other venue
        # types with at least one institution work.
        or_(
            and_(J.type == "journal", F.works_window_plus > 3),
            and_(J.type.is_not(None), J.type != "journal", F.works_count > 0),
        ),
        J.issn_l.is_not(None),
        F.browse_excluded.is_not(True),
        J.publisher_name.is_not(None),
        J.publisher_name != "",
        *([J.issn_l.not_in(sorted(set(ignored)))] if ignored else []),
    ).cte("rows")
    agg = (
        select(
            rows.c.name,
            func.count().label("n_journals"),
            func.coalesce(func.sum(rows.c.works), 0).label("n_works"),
            func.count().filter(rows.c.deal_covered.is_(True)).label("deal_journals"),
            *[func.count().filter(rows.c.oa_type == t).label(t) for t in OA_TYPES],
            *[func.count().filter(rows.c.quartile == q).label(q.lower()) for q in QUARTILES],
            func.count().filter(rows.c.apc_any).label("apc_journals"),
            func.min(rows.c.apc_euro).label("eur_min"),
            func.max(rows.c.apc_euro).label("eur_max"),
        )
        .group_by(rows.c.name)
        .cte("agg")
    )
    # Journal topic entries (display_name required; label = subfield or the
    # topic name itself, matching topic_mass). Set-returning function in
    # FROM: Postgres lateralizes these implicitly.
    entries_tv = (
        func.jsonb_array_elements(func.coalesce(rows.c.topics, text("'[]'::jsonb")))
        .table_valued("value", with_ordinality="ord", name="t")
        .render_derived()
    )
    entries = (
        select(
            rows.c.name,
            rows.c.issn_l,
            rows.c.works,
            entries_tv.c.value.op("->>")("display_name").label("dn"),
            func.coalesce(
                func.nullif(entries_tv.c.value.op("->>")("subfield"), ""),
                entries_tv.c.value.op("->>")("display_name"),
            ).label("label"),
            func.coalesce(entries_tv.c.value.op("->>")("count"), "0").cast(Numeric).label("cnt"),
            entries_tv.c.ord,
        )
        .select_from(rows, entries_tv)
        .where(entries_tv.c.value.op("->>")("display_name").is_not(None))
        .cte("entries")
    )
    # Per-journal count-share weighting in one window pass (topic_mass
    # semantics): positive-count venues spread works across their entries;
    # zero-count venues (rows stored before `count` was persisted) pile
    # all works onto the first entry's label.
    weighted = select(
        entries.c.name,
        entries.c.label,
        func.sum(entries.c.cnt)
        .over(partition_by=(entries.c.name, entries.c.issn_l))
        .label("total"),
        case(
            (
                func.sum(entries.c.cnt).over(partition_by=(entries.c.name, entries.c.issn_l)) > 0,
                entries.c.works
                * entries.c.cnt
                / func.sum(entries.c.cnt).over(partition_by=(entries.c.name, entries.c.issn_l)),
            ),
            else_=None,
        ).label("m"),
        func.first_value(entries.c.label)
        .over(partition_by=(entries.c.name, entries.c.issn_l), order_by=entries.c.ord)
        .label("first_label"),
        func.row_number()
        .over(partition_by=(entries.c.name, entries.c.issn_l), order_by=entries.c.ord)
        .label("rn"),
        entries.c.works.label("works"),
    ).cte("weighted")
    mass = (
        select(weighted.c.name, weighted.c.label, weighted.c.m)
        .where(weighted.c.total > 0)
        .union_all(
            select(
                weighted.c.name,
                weighted.c.first_label.label("label"),
                weighted.c.works.label("m"),
            ).where((weighted.c.total <= 0) & (weighted.c.rn == 1))
        )
        .subquery()
    )
    massagg = (
        select(mass.c.name, mass.c.label, func.sum(mass.c.m).label("m"))
        .group_by(mass.c.name, mass.c.label)
        .cte("massagg")
    )
    ranked = select(
        massagg.c.name,
        massagg.c.label,
        massagg.c.m,
        func.row_number()
        .over(
            partition_by=massagg.c.name,
            order_by=(massagg.c.m.desc(), massagg.c.label.asc()),
        )
        .label("rn"),
    ).subquery()
    topics5 = (
        select(
            ranked.c.name,
            func.jsonb_object_agg(ranked.c.label, ranked.c.m).cast(JSONB).label("topics"),
        )
        .where(ranked.c.rn <= TOPICS_PER_DETAIL)
        .group_by(ranked.c.name)
        .subquery()
    )
    # Facet/filter vocabulary: display_names per publisher; duplicates are
    # collapsed into a frozenset during snapshot build (cheaper than a SQL
    # DISTINCT over the ~376k exploded entries).
    labels = (
        select(entries.c.name, func.jsonb_agg(entries.c.dn).cast(JSONB).label("labels"))
        .group_by(entries.c.name)
        .subquery()
    )
    # Sub-brand publisher_names in the group, so search q can reach a
    # canonical group through any of its member names ("IEEE" -> the IEEE
    # group whose display name is the spelled-out institute).
    members = (
        select(
            rows.c.name,
            func.jsonb_agg(func.distinct(rows.c.member)).cast(JSONB).label("members"),
        )
        .group_by(rows.c.name)
        .subquery()
    )
    return (
        select(
            agg,
            func.coalesce(topics5.c.topics, text("'{}'::jsonb")).label("topics"),
            func.coalesce(labels.c.labels, text("'[]'::jsonb")).label("labels"),
            func.coalesce(members.c.members, text("'[]'::jsonb")).label("members"),
        )
        .select_from(agg)
        .outerjoin(topics5, topics5.c.name == agg.c.name)
        .outerjoin(labels, labels.c.name == agg.c.name)
        .outerjoin(members, members.c.name == agg.c.name)
    )


_SNAPSHOT_LOCKS: dict[tuple, asyncio.Lock] = {}


def _snapshot_lock(key: tuple) -> asyncio.Lock:
    lock = _SNAPSHOT_LOCKS.get(key)
    if lock is None:
        if len(_SNAPSHOT_LOCKS) > 64:
            for k in [k for k, lk in _SNAPSHOT_LOCKS.items() if not lk.locked()]:
                _SNAPSHOT_LOCKS.pop(k, None)
        lock = asyncio.Lock()
        _SNAPSHOT_LOCKS[key] = lock
    return lock


async def _snapshot(
    session: AsyncSession, institution_id: int, years: tuple[int, int] | None = None
) -> dict[str, PublisherRow]:
    """Publisher aggregation for one institution, cached until the next
    harvest bump or 24h. An active publication-year range joins the key
    (search.facets convention): the year-scoped swap runs at query time,
    so year-scoped snapshots cache separately from the denormalized one."""
    cache_key = (
        "publishers_snap",
        institution_id,
        digest(sorted(get_settings().ignored_issns)),
        await cache_epoch(session),
        years,
    )
    hit = await cache_fetch(SNAPSHOT_CACHE, cache_key, SNAPSHOT_TTL)
    if hit is not None:
        return hit
    async with _snapshot_lock(cache_key):
        hit = await cache_fetch(SNAPSHOT_CACHE, cache_key, SNAPSHOT_TTL)
        if hit is not None:
            return hit
        snap: dict[str, PublisherRow] = {}
        # The entries CTE's set-returning join is implicitly lateral in
        # Postgres; SQLAlchemy mistakes it for a cartesian product.
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore", message=".*cartesian product.*", category=sa_exc.SAWarning
            )
            result = await session.execute(_snapshot_query(institution_id, years))
        for r in result.all():
            topics = sorted(
                ({"name": name, "n": float(n)} for name, n in (r.topics or {}).items()),
                key=lambda t: (-t["n"], t["name"]),
            )
            labels = frozenset(r.labels or ())
            snap[r.name] = PublisherRow(
                name=r.name,
                n_journals=r.n_journals,
                n_works=int(r.n_works or 0),
                deal_journals=r.deal_journals,
                oa_counts={t: getattr(r, t) for t in OA_TYPES},
                quartile_counts={q.lower(): getattr(r, q.lower()) for q in QUARTILES},
                apc_journals=r.apc_journals,
                eur_min=float(r.eur_min) if r.eur_min is not None else None,
                eur_max=float(r.eur_max) if r.eur_max is not None else None,
                topics=topics,
                labels=labels,
                labels_lower=frozenset(lab.lower() for lab in labels),
                members_lower=frozenset(m.lower() for m in (r.members or ())),
            )
        cache_put(SNAPSHOT_CACHE, cache_key, snap)
        return snap


def _order_pubs(
    pubs: list[PublisherRow], sort: str, q: str | None, dir: str | None
) -> list[PublisherRow]:
    """Sort with the SQL convention: head direction, ties broken by
    (lower(name), name) ascending; two stable passes keep that intact."""

    def head(p: PublisherRow) -> Any:
        if sort == "name":
            return p.name.lower()
        if sort == "journals":
            return p.n_journals
        if sort == "deals":
            return p.deal_journals
        if sort == "apc":
            return p.eur_max or 0
        if sort == "relevance" and q:
            ql = q.strip().lower()
            prefix = p.name.lower().startswith(ql) or any(m.startswith(ql) for m in p.members_lower)
            return 1 if prefix else 0
        return p.n_works  # works, and relevance without q

    # Natural direction per key (name asc, every count desc); an explicit
    # dir overrides. The sort select's labels assume these naturals.
    natural = "asc" if sort == "name" else "desc"
    direction = dir if dir in ("asc", "desc") else natural
    pubs.sort(key=lambda p: (p.name.lower(), p.name))
    pubs.sort(key=head, reverse=direction == "desc")
    return pubs


def _item(
    p: PublisherRow,
    topics: list[dict[str, Any]],
    external_ids: dict[str, Any] | None = None,
) -> dict[str, Any]:
    q = p.quartile_counts
    return {
        "name": p.name,
        "n_journals": p.n_journals,
        "n_works": p.n_works,
        "deal_journals": p.deal_journals,
        "oa_types": dict(p.oa_counts),
        "quartiles": {
            "q1": q["q1"],
            "q2": q["q2"],
            "q3": q["q3"],
            "q4": q["q4"],
            "none": p.n_journals - sum(q.values()),
        },
        "apc": {
            "n_journals": p.apc_journals,
            "eur_min": p.eur_min,
            "eur_max": p.eur_max,
        },
        "topics": topics,
        "external_ids": external_ids or {},
    }


async def _facets(
    session: AsyncSession,
    institution_id: int,
    years: tuple[int, int] | None,
    q: str | None,
    filters: dict[str, Any],
    base: list[PublisherRow],
    preds: dict[str, Any],
) -> dict[str, dict[str, int]]:
    """The facet counts over `base` under `preds`, cached like the search's
    facets: every page turn recomputed them, 85 ms over 12,000 publishers.
    The snapshot (institution, ignore list, epoch, years), the free-text
    query and the dimension filters fix the counts, so they are the key. A
    free-text query expires after an hour, a filter selection after a day
    (search.facets convention)."""
    key = (
        "publisher_facets",
        institution_id,
        digest(sorted(get_settings().ignored_issns)),
        await cache_epoch(session),
        years,
        q,
        digest(filters),
    )
    hit = await cache_fetch(FACET_CACHE, key, 3600 if q else 86400)
    if hit is not None:
        return hit
    facets = publisher_facets(base, preds, quartiles=QUARTILES, oa_types=OA_TYPES)
    facets["topic"] = publisher_topic_facet(base, preds, TOPIC_FACET_LIMIT)
    cache_put(FACET_CACHE, key, facets)
    return facets


async def search_publishers(
    session: AsyncSession,
    *,
    institution_id: int,
    q: str | None = None,
    oa_types: list[str] | None = None,
    deal: str = "any",
    quartiles: list[str] | None = None,
    topic: list[str] | None = None,
    sizes: list[str] | None = None,
    has_apc: bool | None = None,
    has_works: bool | None = None,
    sort: str | None = None,
    dir: str | None = None,
    offset: int = 0,
    limit: int = DEFAULT_LIMIT,
    include_facets: bool = True,
    years: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Publisher roster for one institution: total is the filter match count,
    items the offset/limit page of the sorted matches (default sort
    relevance-with-q, else works desc). An active publication-year range
    serves a snapshot whose works counts (n_works, works sort, has_works
    facet, topic weighting) come from the clamped stats range; the roster
    membership, journal counts and every other attribute stay unfiltered."""
    snap = await _snapshot(session, institution_id, years)
    q = q.strip() if q and q.strip() else None
    q_lower = q.lower() if q else None

    def q_hit(p: PublisherRow, q_lower: str) -> bool:
        return q_lower in p.name.lower() or any(q_lower in m for m in p.members_lower)

    # The q filter rides along in facet counts; the dimension filters don't
    # (drop-own-dimension).
    q_base = [p for p in snap.values() if q_hit(p, q_lower)] if q_lower else list(snap.values())
    filters: dict[str, Any] = {
        "oa_types": oa_types,
        "deal": deal,
        "quartiles": quartiles,
        "topic": topic,
        "sizes": sizes,
        "has_apc": has_apc,
        "has_works": has_works,
    }
    preds = publisher_predicates(**filters)
    matches = [p for p in q_base if passes(p, preds)]

    if sort is None:
        sort = "relevance" if q else "works"
    page = _order_pubs(matches, sort, q, dir)[offset : offset + min(limit, MAX_LIMIT)]
    items = [_item(p, p.topics[:TOPICS_PER_ITEM]) for p in page]
    facets: dict[str, dict[str, int]] = {}
    if include_facets:
        facets = await _facets(session, institution_id, years, q, filters, q_base, preds)
    return {"items": items, "total": len(matches), "facets": facets}


async def group_issns(session: AsyncSession, institution_id: int, name: str) -> list[str] | None:
    """The browsable journal ISSN set under one canonical publisher key;
    sub-brand names resolve with one narrow journals lookup instead of the
    per-publisher snapshot (the snapshot rebuild would gate every cold
    CSV/gap request on the browsable list's multi-second topic pipeline).
    None = no browsable journal under this key (404 upstream)."""
    F = JournalFlags
    key = grouping_key()
    ignored = get_settings().ignored_issns
    resolved = (
        await session.execute(
            select(key)
            .join(F, (F.institution_id == institution_id) & (F.issn_l == Journal.issn_l))
            .where(
                or_(
                    func.lower(key) == name.lower(),
                    func.lower(Journal.publisher_name) == name.lower(),
                ),
                # Browsable cutoffs, mirroring the snapshot's rows CTE.
                or_(
                    and_(Journal.type == "journal", F.works_window_plus > 3),
                    and_(
                        Journal.type.is_not(None),
                        Journal.type != "journal",
                        F.works_count > 0,
                    ),
                ),
                Journal.issn_l.is_not(None),
                F.browse_excluded.is_not(True),
                Journal.publisher_name.is_not(None),
                Journal.publisher_name != "",
                *([Journal.issn_l.not_in(sorted(set(ignored)))] if ignored else []),
            )
            .limit(1)
        )
    ).scalar()
    if resolved is None:
        return None
    name = resolved
    subq = (
        base_query(institution_id=institution_id)
        .where(
            grouping_key() == name,
            Journal.publisher_name.is_not(None),
            Journal.publisher_name != "",
        )
        .subquery()
    )
    return [r.issn_l for r in (await session.execute(select(subq.c.issn_l))).all()]


async def publisher_detail(
    session: AsyncSession,
    institution: Institution,
    name: str,
    years: tuple[int, int] | None = None,
    parts: list[str] | None = None,
    include_gaps: bool = True,
) -> dict[str, Any] | None:
    """Full publisher bundle; None = no browsable journal under this
    canonical key (404 upstream). Deals reuse the journal-detail
    participation join. parts (pipe-joined standalone|chapter|part)
    filters the CRIS-gap card's rows and total; when include_gaps=False,
    the heavy CRIS-gap/chapter-rollup queries are skipped (the UI loads
    them lazily via /cris-gaps when expanded)."""
    iid = institution.id
    swr_key = (
        "publisher_detail",
        iid,
        name,
        years,
        tuple(parts or ()) if include_gaps else (),
        include_gaps,
    )
    epoch = await cache_epoch(session)
    fresh, bundle = await swr_fetch(SWR_CACHE, swr_key, epoch)
    if fresh:
        return bundle
    if bundle is not None:
        swr_schedule(
            SWR_CACHE, swr_key, _publisher_bundle_factory(iid, name, years, parts, include_gaps)
        )
        return bundle
    epoch, bundle = await _build_publisher_bundle(
        session, institution, name, years=years, parts=parts, include_gaps=include_gaps
    )
    if bundle is None:
        return None
    swr_put(SWR_CACHE, swr_key, epoch, bundle)
    return bundle


def _publisher_bundle_factory(iid, name, years, parts, include_gaps):
    async def _factory():
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from ..db import get_engine

        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            inst = (await session.scalars(select(Institution).where(Institution.id == iid))).one()
            return await _build_publisher_bundle(
                session, inst, name, years=years, parts=parts, include_gaps=include_gaps
            )

    return _factory


async def _build_publisher_bundle(
    session: AsyncSession,
    institution: Institution,
    name: str,
    *,
    years: tuple[int, int] | None,
    parts: list[str] | None,
    include_gaps: bool = True,
) -> tuple[Any, dict[str, Any] | None]:
    """The uncached publisher bundle; returns (epoch, bundle | None)."""
    iid = institution.id
    snapshot = await _snapshot(session, iid, years)
    pub = snapshot.get(name)
    if pub is None:
        # Sub-brand name requested (e.g. "Cambridge University Press" groups
        # under its OpenAlex lineage root "University of Cambridge"):
        # resolve to the canonical group so the page exists.
        for group_name, p in snapshot.items():
            if name.lower() in p.members_lower:
                name, pub = group_name, p
                break
        if pub is None:
            return await cache_epoch(session), None

    # External registry refs for the detail header. One Publishers-row
    # lookup serves the Open Access NL slug and the ROR link the
    # publisher_ror harvest wrote; a missing row leaves them None. The
    # platform host keys the AI-policy probe row.
    registry = (
        await session.execute(
            select(
                Publisher.openaccess_nl_slug,
                Publisher.ror_id,
                Publisher.ror_match_method,
                Publisher.ror_matched_at,
                Publisher.ror_country_code,
                Publisher.ror_country_name,
                Publisher.ror_types,
                Publisher.platform_host,
            ).where(Publisher.name == name)
        )
    ).first()
    slug = registry.openaccess_nl_slug if registry else None
    # ROR registration url for the detail header. jisc_publishers has no
    # fk to publishers: match by name, exact case first (Postgres sorts
    # false before true), then case-insensitive; lowest id breaks ties.
    # The stored publishers.ror_id (registry-id match) wins over this
    # name-matched link when both exist.
    jisc_ror = await session.scalar(
        select(JiscPublisher.ror)
        .where(
            JiscPublisher.ror.is_not(None),
            func.lower(JiscPublisher.name) == name.lower(),
        )
        .order_by(JiscPublisher.name != name, JiscPublisher.id)
        .limit(1)
    )
    ror = registry.ror_id if registry and registry.ror_id else jisc_ror
    # The platform host's probed AI/TDM policy; a dict (not a model)
    # because the bundle is cached.
    platform_host = registry.platform_host if registry else None
    ai_policy = None
    if platform_host:
        fetched = await ai_policy_for_host(session, platform_host)
        ai_policy = fetched.model_dump(mode="json") if fetched else None

    # Same page assembly as search_journals (no facets, no cursor), scoped
    # to the canonical key so sub-brand publisher_names join the group.
    # The year range swaps the works column for the year-scoped stats sum,
    # exactly like the search (base_query convention).
    subq = (
        base_query(
            institution_id=iid,
            year_from=years[0] if years else None,
            year_to=years[1] if years else None,
        )
        .where(
            grouping_key() == name,
            Journal.publisher_name.is_not(None),
            Journal.publisher_name != "",
        )
        .subquery()
    )
    issns = [r.issn_l for r in (await session.execute(select(subq.c.issn_l))).all()]
    order_col, direction = sort_order("institution_works", subq)
    head = order_col.desc() if direction == "desc" else order_col.asc()
    journal_rows = (
        await session.execute(select(subq).order_by(head, subq.c.issn_l.desc()).limit(JOURNAL_CAP))
    ).all()
    journals = []
    for row in journal_rows:
        item = dict(row._mapping)
        item["twoyr_mean_citedness"] = (
            float(item.pop("twoyr")) if item.get("twoyr") is not None else None
        )
        item.pop("rank", None)
        journals.append(item)
    if journals:
        await attach_apc_display(session, journals)

    # Same participation/override semantics as the journal detail deals.
    # Latest-known deal attribution: a deal belongs to the canonical
    # publisher dominating its coverage list. Flipped/stale journal
    # attributions otherwise surface foreign deals on this page (Wolters
    # Kluwer listing Elsevier's agreement); those become flagged
    # discrepancies instead of deals.
    # One construct instance: two calls would render two distinct bind
    # params and Postgres could not match the GROUP BY expression.
    grp_key = grouping_key()
    # Every (group journal, covering deal) pair for this institution's
    # current deals; the deals section and the discrepancy flags split on
    # attribution. No SQL-side group filter: the coverage of a handful of
    # deals is small, and filtering here avoids a multi-thousand-element
    # IN list that forces a nested-loop plan. The dominant-publisher
    # attribution runs as a separate statement over only the deals this
    # page matched: joined into this query (formerly as a window-agg
    # subquery), a 1-row estimate from the old IS NOT DISTINCT FROM scope
    # put it on the nested loop's inner side and the whole window
    # aggregate re-ran per outer row — 5-10 minute queries on the 264k-row
    # deal_journals sheet (2026-11-19).
    pairs = (
        await session.execute(
            select(
                Journal.issn_l,
                Journal.title,
                Journal.publisher_name,
                DealJournal.deal_id.label("deal_id"),
                Publisher.name.label("deal_publisher"),
            )
            .select_from(DealJournal)
            .join(Deal, Deal.id == DealJournal.deal_id)
            .join(DealInstitution, deal_institution_join(iid))
            .join(Journal, Journal.issn_l == DealJournal.issn_l)
            .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
            .where(Deal.status == "current", dj_scope(iid))
        )
    ).all()
    issn_set = set(issns)
    pairs = [p for p in pairs if p.issn_l in issn_set]
    # Dominant coverage-list publisher per matched deal (rn == 1 of the
    # count-desc window; ties arbitrary, as before).
    deal_grp: dict[int, str] = {}
    deal_n: dict[int, int] = {}
    matched_deal_ids = sorted({p.deal_id for p in pairs})
    if matched_deal_ids:
        attr_rows = (
            await session.execute(
                select(
                    DealJournal.deal_id.label("deal_id"),
                    grp_key.label("grp"),
                    func.count().label("n"),
                )
                .join(Journal, Journal.issn_l == DealJournal.issn_l)
                .where(
                    DealJournal.institution_id.is_(None),
                    DealJournal.excluded.is_not(True),
                    DealJournal.deal_id.in_(matched_deal_ids),
                )
                .group_by(DealJournal.deal_id, grp_key)
            )
        ).all()
        for r in attr_rows:
            if r.deal_id not in deal_n or r.n > deal_n[r.deal_id]:
                deal_n[r.deal_id] = r.n
                deal_grp[r.deal_id] = r.grp
    matched: dict[int, dict[str, Any]] = {}
    mismatches: list[Any] = []
    for pair in pairs:
        if deal_grp.get(pair.deal_id) == name:
            entry = matched.setdefault(
                pair.deal_id, {"deal_id": pair.deal_id, "n": 0, "publisher": pair.deal_publisher}
            )
            entry["n"] += 1
        else:
            mismatches.append(pair)
    deals = []
    if matched:
        deal_rows = (
            (await session.execute(select(Deal).where(Deal.id.in_(matched)))).scalars().all()
        )
        deals = sorted(
            (
                {
                    # Plain fields, not the ORM row: the bundle outlives the
                    # session and is persisted for the next process to serve.
                    "deal": {f: getattr(d, f) for f in DealOut.model_fields if hasattr(d, f)},
                    "publisher_name": matched[d.id]["publisher"],
                    "n_covered": matched[d.id]["n"],
                }
                for d in deal_rows
            ),
            key=lambda row: row["deal"]["id"],
        )
    # One deal per journal: the latest contract (max id) wins, the rest are
    # duplicates of the same flip.
    latest: dict[str, Any] = {}
    for pair in mismatches:
        prev = latest.get(pair.issn_l)
        if prev is None or pair.deal_id > prev.deal_id:
            latest[pair.issn_l] = pair
    discrepancies = sorted(latest.values(), key=lambda p: p.title or "")[:DEAL_DISCREPANCY_CAP]

    stats_rows = (
        (
            await session.execute(
                select(InstitutionWorksStats)
                .where(
                    InstitutionWorksStats.institution_id == iid,
                    InstitutionWorksStats.issn_l.in_(issns),
                    InstitutionWorksStats.year >= institution.data_window_start,
                    InstitutionWorksStats.year
                    <= (
                        institution.data_window_end
                        if institution.data_window_end is not None
                        else 9999
                    ),
                )
                .order_by(InstitutionWorksStats.year)
            )
        )
        .scalars()
        .all()
    )
    # One row per year: the institution's own works (pure_canon) when they
    # have a row, else the OpenAlex institution-filter row; count and OA
    # split always from that same row (see works_query.yearly_works).
    works_by_year = list(reversed(yearly_works(stats_rows)))

    async def _q_authorship(own: AsyncSession):
        return await venue_authorship(own, institution, issns=issns, year_range=years)

    if include_gaps:

        async def _q_gaps(own: AsyncSession):
            return await venue_openalex_only(
                own, institution, issns=issns, year_range=years, parts=parts
            )

        async def _q_chapters(own: AsyncSession):
            return await chapter_rollup(
                own, institution, venue_gap_predicate(institution, issns, years), parts=None
            )

        openalex_only, chapters, ut_authorship = await together(
            session, [_q_gaps, _q_chapters, _q_authorship]
        )
    else:

        async def _q_gaps_counts(own: AsyncSession):
            return await venue_openalex_only_counts(
                own, institution, issns=issns, year_range=years, parts=parts
            )

        openalex_only, ut_authorship = await together(session, [_q_gaps_counts, _q_authorship])
        chapters = {"chapters_total": 0, "books_total": 0, "books": []}

    return await cache_epoch(session), {
        "publisher": _item(
            pub,
            pub.topics[:TOPICS_PER_DETAIL],
            external_ids={
                "openaccess_nl_slug": slug,
                "ror": ror,
                "ror_id": registry.ror_id if registry else None,
                "ror_match_method": registry.ror_match_method if registry else None,
                "ror_matched_at": registry.ror_matched_at if registry else None,
                "ror_country_code": registry.ror_country_code if registry else None,
                "ror_country_name": registry.ror_country_name if registry else None,
                "ror_types": registry.ror_types or [] if registry else [],
            },
        ),
        "journals": journals,
        "deals": [(row["deal"], row["publisher_name"], row["n_covered"]) for row in deals],
        "deal_discrepancies": [
            {
                "title": p.title,
                "publisher_name": p.publisher_name,
                "deal_publisher": p.deal_publisher,
            }
            for p in discrepancies
        ],
        "n_discrepancies": len(latest),
        "works_by_year": works_by_year,
        "ut_authorship": ut_authorship,
        "openalex_only": openalex_only,
        "chapter_rollup": chapters,
        "ai_policy": ai_policy,
    }


async def publisher_cris_gaps(
    session: AsyncSession,
    institution: Institution,
    name: str,
    *,
    years: tuple[int, int] | None = None,
    parts: list[str] | None = None,
) -> dict[str, Any] | None:
    """Lazy CRIS-gap + unfiltered chapter-rollup payload for one publisher."""
    iid = institution.id
    swr_key = ("publisher_cris_gaps", iid, name, years, tuple(parts or ()))
    epoch = await cache_epoch(session)
    fresh, bundle = await swr_fetch(SWR_CACHE, swr_key, epoch)
    if fresh:
        return bundle
    if bundle is not None:
        swr_schedule(SWR_CACHE, swr_key, _publisher_gaps_factory(iid, name, years, parts))
        return bundle
    epoch, bundle = await _build_publisher_gaps(
        session, institution, name, years=years, parts=parts
    )
    if bundle is None:
        return None
    swr_put(SWR_CACHE, swr_key, epoch, bundle)
    return bundle


def _publisher_gaps_factory(iid, name, years, parts):
    async def _factory():
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from ..db import get_engine

        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            inst = (await session.scalars(select(Institution).where(Institution.id == iid))).one()
            return await _build_publisher_gaps(session, inst, name, years=years, parts=parts)

    return _factory


async def _build_publisher_gaps(
    session: AsyncSession,
    institution: Institution,
    name: str,
    *,
    years: tuple[int, int] | None,
    parts: list[str] | None,
) -> tuple[Any, dict[str, Any] | None]:
    issns = await group_issns(session, institution.id, name)
    if issns is None:
        return await cache_epoch(session), None

    async def _q_gaps(own: AsyncSession):
        return await venue_openalex_only(
            own, institution, issns=issns, year_range=years, parts=parts
        )

    async def _q_chapters(own: AsyncSession):
        return await chapter_rollup(
            own, institution, venue_gap_predicate(institution, issns, years), parts=None
        )

    openalex_only, chapters = await together(session, [_q_gaps, _q_chapters])
    return await cache_epoch(session), {
        "openalex_only": openalex_only,
        "chapter_rollup": chapters,
    }
