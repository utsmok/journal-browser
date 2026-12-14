"""Org-unit browsing: authors grouped by faculty, research_group, or
institute.

The author set mirrors the authors list gate (institutions.
require_confirmed_affiliation). Serving follows the publisher-directory
pattern: one cached per-institution snapshot of unit aggregates
(`_snapshot`, 24h TTL + harvest-epoch bump), then filter/sort/page/facets
in Python over the name-keyed rows; per-item topic distributions stay a
query-time GROUP BY for exactly the paged units. Unit membership is the
non-empty grouping column; works/APC/deal rollups bound to the
institution's data window. An explicit publication-year range slices the
cached per-year works walk (`_yearly_unit_walk`) to the clamped range in
Python — same edge population and author gates as the snapshot — while
the roster and attribute columns stay snapshot."""

import asyncio
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy import Numeric, bindparam, case, cast, func, or_, select
from sqlalchemy.dialects.postgresql import ARRAY, distinct_on
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.types import Text as SqlText

from ..config import get_settings
from ..models import (
    ApcEvidence,
    Author,
    AuthorWork,
    Institution,
    Journal,
    JournalFlags,
    OpenalexWork,
    Work,
)
from ..queries import cache_epoch, work_type_not_excluded
from . import fuzzy
from .authorship import (
    CHAPTER_ROLLUP_BOOKS,
    CHAPTER_ROLLUP_SAMPLE,
    GAP_ITEM_CAP,
    OPENALEX_URL,
    _flat_aids,
    _gap_entry_stubs,
    _unavailable,
    aids_gap_predicate,
    attributed_to_any,
    author_ids_openalex_only,
    chapter_rollup,
    group_gap_entries,
    journal_publisher_map,
    local_store_ready,
    not_in_pure,
    store_gates,
    tag_pure_matches,
    ut_authors_for_authorships,
    ut_roster_by_aids,
    work_authors_of,
)
from .cache import (
    SNAPSHOT_CACHE,
    SNAPSHOT_TTL,
    SWR_CACHE,
    cache_fetch,
    cache_put,
    swr_fetch,
    swr_put,
    swr_schedule,
)
from .collaborations import top_partners_for_orgunit
from .concurrency import together
from .search import oa_type_case
from .works_query import (
    WORKS_STRATA,
    YEAR_BUCKETS,
    empty_year_buckets,
    strata_match,
    unit_author_join,
    unit_key,
    unit_work_join,
    work_window,
    work_year_window,
)

DEFAULT_LIMIT = 20
MAX_LIMIT = 100
JOURNAL_CAP = 15
AUTHOR_CAP = 50
#: OA statuses counting toward the top-authors diamond+gold share, and the
#: minimum counted works before an author is ranked by that share.
DIAMOND_GOLD = ("diamond", "gold")
AUTHOR_SHARE_MIN_WORKS = 4
DEAL_USAGE_CAP = 8
TOPICS_PER_ITEM = 3
TOPICS_PER_DETAIL = 5

LEVELS = ("faculty", "group", "institute")
SORT_KEYS = ("relevance", "name", "authors", "works", "deal_works")


@dataclass(slots=True)
class _Unit:
    """One unit row of the cached snapshot."""

    name: str
    faculty: str | None
    n_authors: int
    n_works: int
    n_groups: int | None
    deal_works: int
    apc_euro_total: float
    apc_n: int


def _author_base(iid: int, require_confirmed: bool) -> list[Any]:
    """Author-set gate shared by every unit query."""
    return [
        Author.institution_id == iid,
        *([Author.confirmed.is_(True)] if require_confirmed else []),
    ]


def _unit_attr_rows(institution: Institution, level: str) -> Any:
    """Unit attributes (faculty attribute, group count) over the authors
    table alone. The works-derived columns (n_authors, n_works,
    deal_works) and the APC rollup live in `_unit_counts_rows` /
    `_unit_apc_rows`, which serve every level in one statement each."""
    iid = institution.id
    require_confirmed = institution.require_confirmed_affiliation
    key = unit_key(level)
    agg_cols: list[Any] = [
        key.label("name"),
        func.max(Author.faculty).label("faculty"),
    ]
    if level == "faculty":
        agg_cols.append(
            func.count(func.distinct(Author.research_group))
            .filter(Author.research_group.is_not(None), Author.research_group != "")
            .label("n_groups")
        )
    return (
        select(*agg_cols)
        .where(*_author_base(iid, require_confirmed), key.is_not(None), key != "")
        .group_by(key)
        .subquery()
    )


def _any_unit_named() -> Any:
    """Author belongs to at least one unit level: the union gate behind
    the all-levels walks (each walk's GROUPING SET then splits the edges
    by the level's own non-empty key)."""
    return or_(
        (Author.faculty.is_not(None)) & (Author.faculty != ""),
        (Author.research_group.is_not(None)) & (Author.research_group != ""),
        (Author.institute.is_not(None)) & (Author.institute != ""),
    )


_LEVEL_KEYS: tuple[tuple[str, int], ...] = (("faculty", 0), ("group", 1), ("institute", 2))


@dataclass(slots=True)
class _YearlyUnitWalk:
    """One full-window works walk for every level, split by year.

    by_year maps level -> unit key -> year -> (n_works, deal_works) over
    that year's distinct works, author_masks maps level -> unit key ->
    bitmask -> distinct authors (bit `year - base_year` set when the
    author has >= 1 qualifying work in the unit that year), apcs holds
    the full-window APC rollups. Strictly additive across years: a Work
    has one year, so a range slice can sum the per-year buckets without
    double counting."""

    base_year: int
    max_year: int
    by_year: dict[str, dict[str, dict[int, tuple[int, int]]]]
    author_masks: dict[str, dict[str, dict[int, int]]]
    apcs: dict[str, dict[str, tuple[float, int]]]


def _empty_walk() -> _YearlyUnitWalk:
    return _YearlyUnitWalk(
        0,
        -1,
        {lv: {} for lv, _ in _LEVEL_KEYS},
        {lv: {} for lv, _ in _LEVEL_KEYS},
        {lv: {} for lv, _ in _LEVEL_KEYS},
    )


async def _yearly_unit_walk(session: AsyncSession, institution: Institution) -> _YearlyUnitWalk:
    """The cached per-year works walk for one institution
    (`orgunits_yearly_v1`, SNAPSHOT_TTL + harvest-epoch bump, one build
    per key via `_snapshot_lock`).

    The batched walk's five small statements run once with
    `year_range=None` and `Work.year` added to the works SELECT; the
    single edge loop buckets the distinct works and per-author year
    bitmasks per (level, unit) and rolls up the APC evidence exactly as
    the old per-range walk did. Every publication-year range is then a
    Python slice (`_slice_walk_counts`), so one walk serves them all."""
    cache_key = ("orgunits_yearly_v1", institution.id, await cache_epoch(session))
    hit = await cache_fetch(SNAPSHOT_CACHE, cache_key, SNAPSHOT_TTL)
    if hit is not None:
        return hit
    async with _snapshot_lock(cache_key):
        hit = await cache_fetch(SNAPSHOT_CACHE, cache_key, SNAPSHOT_TTL)
        if hit is not None:
            return hit
        iid = institution.id
        author_rows = (
            await session.execute(
                select(
                    Author.pure_uuid, Author.faculty, Author.research_group, Author.institute
                ).where(
                    *_author_base(iid, institution.require_confirmed_affiliation),
                    _any_unit_named(),
                )
            )
        ).all()
        authors: dict[str, tuple[Any, Any, Any]] = {
            r.pure_uuid: (r.faculty, r.research_group, r.institute) for r in author_rows
        }
        if not authors:
            walk = _empty_walk()
            cache_put(SNAPSHOT_CACHE, cache_key, walk)
            return walk
        edges = (
            await session.execute(
                select(AuthorWork.author_pure_uuid, AuthorWork.work_pure_uuid)
                .join(
                    Author,
                    (Author.institution_id == iid)
                    & (Author.pure_uuid == AuthorWork.author_pure_uuid),
                )
                .where(
                    AuthorWork.institution_id == iid,
                    *_author_base(iid, institution.require_confirmed_affiliation),
                    _any_unit_named(),
                )
            )
        ).all()
        work_ids = sorted({r.work_pure_uuid for r in edges})
        if not work_ids:
            walk = _empty_walk()
            cache_put(SNAPSHOT_CACHE, cache_key, walk)
            return walk
        work_rows = (
            await session.execute(
                select(Work.pure_uuid, Work.journal_issn_l, Work.doi_normalized, Work.year).where(
                    Work.institution_id == iid,
                    Work.pure_uuid == func.any(bindparam("wids", work_ids, ARRAY(SqlText))),
                    Work.retired_at.is_(None),
                    *work_year_window(institution, None),
                    work_type_not_excluded(Work.work_type),
                )
            )
        ).all()
        if not work_rows:
            walk = _empty_walk()
            cache_put(SNAPSHOT_CACHE, cache_key, walk)
            return walk
        works: dict[str, tuple[Any, Any, int]] = {
            r.pure_uuid: (r.journal_issn_l, r.doi_normalized, r.year) for r in work_rows
        }
        deal_issns = set(
            await session.scalars(
                select(JournalFlags.issn_l).where(
                    JournalFlags.institution_id == iid,
                    JournalFlags.deal_covered.is_(True),
                )
            )
        )
        evidence = {
            r.doi: r.euro
            for r in (
                await session.execute(
                    select(ApcEvidence.doi, ApcEvidence.euro)
                    .where(
                        ApcEvidence.institution_id == iid,
                        ApcEvidence.doi.is_not(None),
                    )
                    .ext(distinct_on(ApcEvidence.doi))
                    .order_by(
                        ApcEvidence.doi,
                        ApcEvidence.period.desc().nulls_last(),
                        ApcEvidence.id.desc(),
                    )
                )
            ).all()
        }
        valid_years = [r.year for r in work_rows if 1900 <= r.year <= 2100]
        if not valid_years:
            walk = _empty_walk()
            cache_put(SNAPSHOT_CACHE, cache_key, walk)
            return walk
        base_year = min(valid_years)
        max_year = max(valid_years)
        if max_year - base_year > 62:
            base_year = max(base_year, max_year - 62)
        #: per level: unit key -> year -> work uuid -> deal flag (True once
        #: any edge's journal is deal covered); per-author year bitmasks;
        #: unit key -> doi -> best euro (set only when evidence exists)
        acc: dict[str, dict[str, dict[int, dict[str, bool]]]] = {lv: {} for lv, _ in _LEVEL_KEYS}
        author_bits: dict[str, dict[str, dict[str, int]]] = {lv: {} for lv, _ in _LEVEL_KEYS}
        apc_pairs: dict[str, dict[str, dict[str, Any]]] = {lv: {} for lv, _ in _LEVEL_KEYS}
        for row in edges:
            work = works.get(row.work_pure_uuid)
            if work is None:
                continue
            issn, doi, year = work
            if year < base_year or year > max_year:
                continue
            deal = issn in deal_issns
            unit_keys = authors[row.author_pure_uuid]
            for level, idx in _LEVEL_KEYS:
                key = unit_keys[idx]
                if not key:
                    continue
                year_bucket = acc[level].setdefault(key, {}).setdefault(year, {})
                year_bucket[row.work_pure_uuid] = year_bucket.get(row.work_pure_uuid, False) or deal
                bits = author_bits[level].setdefault(key, {})
                bits[row.author_pure_uuid] = bits.get(row.author_pure_uuid, 0) | 1 << (
                    year - base_year
                )
                if doi is not None and doi in evidence:
                    apc_pairs[level].setdefault(key, {}).setdefault(doi, evidence[doi])
        by_year: dict[str, dict[str, dict[int, tuple[int, int]]]] = {}
        author_masks: dict[str, dict[str, dict[int, int]]] = {}
        for level, _ in _LEVEL_KEYS:
            by_year[level] = {
                key: {
                    year: (len(bucket), sum(1 for flag in bucket.values() if flag))
                    for year, bucket in years.items()
                }
                for key, years in acc[level].items()
            }
            author_masks[level] = {
                key: dict(Counter(bits.values())) for key, bits in author_bits[level].items()
            }
        apcs: dict[str, dict[str, tuple[float, int]]] = {}
        for level, _ in _LEVEL_KEYS:
            apcs[level] = {}
            for key, dois in apc_pairs[level].items():
                euros = list(dois.values())
                total = sum((e for e in euros if e is not None), Decimal(0))
                apcs[level][key] = (float(total), sum(1 for e in euros if e is not None))
        walk = _YearlyUnitWalk(base_year, max_year, by_year, author_masks, apcs)
        cache_put(SNAPSHOT_CACHE, cache_key, walk)
        return walk


def _slice_walk_counts(
    walk: _YearlyUnitWalk, year_range: tuple[int, int] | None
) -> dict[str, dict[str, tuple[int, int, int]]]:
    """The walk's works-derived columns inside the clamped range (the
    full walk window when `year_range` is None): counts maps level ->
    unit key -> (n_authors, n_works, deal_works), and units without
    in-range works are left out so callers default them to zero."""
    lo, hi = (walk.base_year, walk.max_year) if year_range is None else year_range
    clamped_lo = max(lo, walk.base_year)
    clamped_hi = min(hi, walk.max_year)
    if clamped_lo > clamped_hi:
        return {lv: {} for lv, _ in _LEVEL_KEYS}
    range_mask = ((1 << (clamped_hi - clamped_lo + 1)) - 1) << (clamped_lo - walk.base_year)
    counts: dict[str, dict[str, tuple[int, int, int]]] = {}
    for level, _ in _LEVEL_KEYS:
        level_counts: dict[str, tuple[int, int, int]] = {}
        for key, years in walk.by_year[level].items():
            n_works = sum(nw for y, (nw, _) in years.items() if clamped_lo <= y <= clamped_hi)
            deal_works = sum(dw for y, (_, dw) in years.items() if clamped_lo <= y <= clamped_hi)
            n_authors = sum(
                cnt
                for mask, cnt in walk.author_masks.get(level, {}).get(key, {}).items()
                if mask & range_mask
            )
            if n_works > 0 or n_authors > 0:
                level_counts[key] = (n_authors, n_works, deal_works)
        counts[level] = level_counts
    return counts


def _item(row: Any, level: str, topics: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "level": level,
        "name": row.name,
        # The faculty attribute is only set on the group level (contract).
        "faculty": row.faculty if level == "group" else None,
        "n_authors": row.n_authors,
        "n_works": int(row.n_works or 0),
        "n_groups": row.n_groups if level == "faculty" else None,
        "deal_works": int(row.deal_works),
        "apc_euro_total": float(row.apc_euro_total),
        "apc_n": int(row.apc_n),
        "topics": topics,
    }


async def _unit_topics(
    session: AsyncSession,
    iid: int,
    level: str,
    require_confirmed: bool,
    names: list[str] | None,
    top: int,
) -> dict[str, list[dict[str, Any]]]:
    """Author-count topic distribution per unit (authors.primary_topic)."""
    if names is not None and not names:
        return {}
    key = unit_key(level)
    conds = [*_author_base(iid, require_confirmed), Author.primary_topic.is_not(None)]
    if names:
        conds.append(key.in_(names))
    rows = (
        await session.execute(
            select(key.label("name"), Author.primary_topic.label("topic"), func.count().label("n"))
            .where(*conds)
            .group_by(key, Author.primary_topic)
        )
    ).all()
    counts: dict[str, list[tuple[str, int]]] = {}
    for row in rows:
        counts.setdefault(row.name, []).append((row.topic, row.n))
    return {
        name: [
            {"name": topic, "n": n}
            for topic, n in sorted(rows_, key=lambda kv: (-kv[1], kv[0]))[:top]
        ]
        for name, rows_ in counts.items()
    }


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


def _unit_from_attrs(r: Any, level: str) -> _Unit:
    """Attribute-only _Unit; the works-derived columns fill from the
    all-levels counts walk."""
    return _Unit(
        name=r.name,
        faculty=r.faculty,
        n_authors=0,
        n_works=0,
        n_groups=r.n_groups if level == "faculty" else None,
        deal_works=0,
        apc_euro_total=0.0,
        apc_n=0,
    )


def _level_of(row: Any) -> str | None:
    """The one level whose key the row carries (each GROUPING SET row has
    exactly one non-NULL unit column)."""
    if row.faculty is not None:
        return "faculty"
    if row.research_group is not None:
        return "group"
    if row.institute is not None:
        return "institute"
    return None


async def _snapshot(session: AsyncSession, institution: Institution) -> dict[str, dict[str, _Unit]]:
    """Per-level unit roster for one institution, cached until the next
    harvest bump or 24h (publishers-snapshot pattern). Five read-only
    statements: the three authors-table attribute queries and the cached
    per-year works walk, whose full-window slice fills the works-derived
    columns and whose APC rollups serve all three levels at once."""
    cache_key = (
        "orgunits_snap",
        institution.id,
        await cache_epoch(session),
    )
    hit = await cache_fetch(SNAPSHOT_CACHE, cache_key, SNAPSHOT_TTL)
    if hit is not None:
        return hit
    async with _snapshot_lock(cache_key):
        hit = await cache_fetch(SNAPSHOT_CACHE, cache_key, SNAPSHOT_TTL)
        if hit is not None:
            return hit
        snap: dict[str, dict[str, _Unit]] = {level: {} for level in LEVELS}
        for level in LEVELS:
            for r in (await session.execute(select(_unit_attr_rows(institution, level)))).all():
                snap[level][r.name] = _unit_from_attrs(r, level)
        walk = await _yearly_unit_walk(session, institution)
        counts_by_level = _slice_walk_counts(walk, None)
        for level in LEVELS:
            for name, (n_authors, n_works, deal_works) in counts_by_level[level].items():
                unit = snap[level].get(name)
                if unit is None:
                    # An edge key with no authors-table roster row (cannot
                    # happen: both walk the same gate) stays unlisted.
                    continue
                unit.n_authors = n_authors
                unit.n_works = n_works
                unit.deal_works = deal_works
            for name, (euro_total, apc_n) in walk.apcs[level].items():
                unit = snap[level].get(name)
                if unit is None:
                    continue
                unit.apc_euro_total = euro_total
                unit.apc_n = apc_n
        cache_put(SNAPSHOT_CACHE, cache_key, snap)
        return snap


async def _scoped_units(
    session: AsyncSession,
    institution: Institution,
    level: str,
    year_range: tuple[int, int] | None,
    units: dict[str, _Unit],
) -> dict[str, _Unit]:
    """The snapshot roster with the works-derived columns (n_authors,
    n_works, deal_works) sliced from the cached per-year walk to the
    clamped range, or the whole data window when `year_range` is None
    (the snapshot counts already are that slice, so no extra work runs).
    Attribute columns (faculty, group count, APC rollups) keep the
    snapshot values and units without in-range works stay listed at zero
    (the authors-list convention)."""
    if year_range is None:
        scoped = {name: (u.n_authors, u.n_works, u.deal_works) for name, u in units.items()}
    else:
        scoped = _slice_walk_counts(await _yearly_unit_walk(session, institution), year_range)[
            level
        ]
    out: dict[str, _Unit] = {}
    for name, u in units.items():
        counts = scoped.get(name)
        out[name] = _Unit(
            name=name,
            faculty=u.faculty,
            n_authors=counts[0] if counts else 0,
            n_works=counts[1] if counts else 0,
            n_groups=u.n_groups,
            deal_works=counts[2] if counts else 0,
            apc_euro_total=u.apc_euro_total,
            apc_n=u.apc_n,
        )
    return out


def _order_units(sort: str, q: str | None) -> tuple[Any, str]:
    """(sort key over _Unit rows, natural direction). SQL convention: head
    direction, ties broken by (lower(name), name) ascending."""

    def head(u: _Unit) -> Any:
        if sort == "name":
            return u.name.lower()
        if sort == "authors":
            return u.n_authors
        if sort == "deal_works":
            return u.deal_works
        if sort == "relevance" and q and q.strip():
            return 1 if u.name.lower().startswith(q.strip().lower()) else 0
        return u.n_works  # works, and relevance without q

    return head, "desc" if sort != "name" else "asc"


def _matches_q(u: _Unit, q: str) -> bool:
    """SQL ilike '%q%' twin plus trigram typo tolerance: case-insensitive
    substring of the raw name (LIKE metacharacters stay literal, same as
    the escaped SQL path), or fuzzy word similarity so "pilosophy" finds
    the Philosophy group. Runs over the in-memory snapshot, so the fuzzy
    arm mirrors pg_trgm's trigrams in Python (services.fuzzy)."""
    ql = q.lower()
    if ql in u.name.lower():
        return True
    return fuzzy.word_similarity(q, u.name) >= fuzzy.WORD_SIMILARITY_THRESHOLD


def _snapshot_facets(
    units: list[_Unit],
    level: str,
    wanted_faculty: set[str] | None,
    works: list[str] | None,
    uses_deals: bool | None,
) -> dict[str, dict[str, int]]:
    """Drop-own-dimension counts over the snapshot's pre-filtered rows
    (each facet re-applies every filter except its own; q already
    filtered the caller's copy)."""

    def _count(skip: str) -> list[_Unit]:
        rows = units
        if skip != "faculty" and wanted_faculty is not None:
            rows = [u for u in rows if (u.faculty or "").lower() in wanted_faculty]
        if skip != "works" and works:
            rows = [u for u in rows if strata_match(u.n_works, works)]
        if skip != "uses_deals" and uses_deals is True:
            rows = [u for u in rows if u.deal_works > 0]
        return rows

    facets: dict[str, dict[str, int]] = {}
    if level == "group":
        counts: dict[str, int] = {}
        for u in _count("faculty"):
            if u.faculty:
                counts[u.faculty] = counts.get(u.faculty, 0) + 1
        facets["faculty"] = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
    facets["size"] = {
        stratum: sum(1 for u in _count("works") if strata_match(u.n_works, [stratum]))
        for stratum in WORKS_STRATA
    }
    rows = _count("uses_deals")
    facets["uses_deals"] = {
        "yes": sum(1 for u in rows if u.deal_works > 0),
        "no": sum(1 for u in rows if u.deal_works == 0),
    }
    return facets


async def search_orgunits(
    session: AsyncSession,
    *,
    institution: Institution,
    level: str,
    q: str | None = None,
    faculty: list[str] | None = None,
    works: list[str] | None = None,
    uses_deals: bool | None = None,
    sort: str | None = None,
    dir: str | None = None,
    offset: int = 0,
    limit: int = DEFAULT_LIMIT,
    include_facets: bool = True,
    year_range: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Unit roster for one institution: total is the filter match count,
    items the offset/limit page of the sorted matches (default sort
    relevance-with-q, else works desc). Serves from the cached unit
    snapshot plus the cached scoped counts; only the page's topic
    distributions hit the database.

    The works-derived columns (n_works, deal_works, n_authors = members
    with >=1 work) always come from `_scoped_units`, with or without a
    publication-year range, so a work shared by several members counts
    once. The works strata filter, size/uses_deals facets,
    authors|works|deal_works sorts and total evaluate those columns; the
    faculty facet and the attribute columns stay snapshot."""
    require_confirmed = institution.require_confirmed_affiliation
    snapshot = await _snapshot(session, institution)
    units = snapshot.get(level, {})
    units = await _scoped_units(session, institution, level, year_range, units)
    matches = list(units.values())

    wanted_faculty = {f.lower() for f in faculty} if faculty and level == "group" else None
    if wanted_faculty is not None:
        matches = [u for u in matches if (u.faculty or "").lower() in wanted_faculty]
    if works:
        matches = [u for u in matches if strata_match(u.n_works, works)]
    if uses_deals is True:
        matches = [u for u in matches if u.deal_works > 0]
    if q and q.strip():
        matches = [u for u in matches if _matches_q(u, q.strip())]
    total = len(matches)

    if sort is None:
        sort = "relevance" if q and q.strip() else "works"
    head, direction = _order_units(sort, q)
    # An explicit dir overrides the key's natural direction.
    if dir in ("asc", "desc"):
        direction = dir
    matches.sort(key=lambda u: (u.name.lower(), u.name))
    matches.sort(key=head, reverse=direction == "desc")
    page = matches[offset : offset + min(limit, MAX_LIMIT)]

    topics = await _unit_topics(
        session, institution.id, level, require_confirmed, [u.name for u in page], TOPICS_PER_ITEM
    )
    items = [_item(u, level, topics.get(u.name, [])) for u in page]

    facets: dict[str, dict[str, int]] = {}
    if include_facets:
        facets = _snapshot_facets(list(units.values()), level, wanted_faculty, works, uses_deals)
    return {"level": level, "items": items, "total": int(total), "facets": facets}


async def orgunit_detail(
    session: AsyncSession,
    institution: Institution,
    level: str,
    name: str,
    year_range: tuple[int, int] | None = None,
    sort: str = "share",
    include_gaps: bool = True,
) -> dict[str, Any] | None:
    """Full unit bundle; None = unknown unit (404 upstream).

    When include_gaps=False, skips the expensive author_ids_openalex_only
    and chapter_rollup queries so initial detail views load quickly; the UI
    loads gaps lazily from /cris-gaps when expanded.
    """
    iid = institution.id
    swr_key = ("unit_detail", iid, level, name, year_range, sort, include_gaps)
    epoch = await cache_epoch(session)
    fresh, bundle = await swr_fetch(SWR_CACHE, swr_key, epoch)
    if fresh:
        return bundle
    if bundle is not None:
        # Stale: serve it, rebuild in the background on a fresh session
        # (this request's session closes when the response is sent).
        swr_schedule(
            SWR_CACHE,
            swr_key,
            _unit_bundle_factory(iid, level, name, year_range, sort, include_gaps),
        )
        return bundle
    epoch, bundle = await _build_unit_bundle(
        session,
        institution,
        level,
        name,
        year_range=year_range,
        sort=sort,
        include_gaps=include_gaps,
    )
    if bundle is None:
        return None
    swr_put(SWR_CACHE, swr_key, epoch, bundle)
    return bundle


def _unit_bundle_factory(iid, level, name, year_range, sort, include_gaps):
    async def _factory():
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from ..db import get_engine

        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            inst = (await session.scalars(select(Institution).where(Institution.id == iid))).one()
            # _build_unit_bundle already returns (epoch, bundle).
            return await _build_unit_bundle(
                session,
                inst,
                level,
                name,
                year_range=year_range,
                sort=sort,
                include_gaps=include_gaps,
            )

    return _factory


def _gap_predicates(
    institution: Institution, aids: list[str], year_range: tuple[int, int] | None
) -> list[Any]:
    """Store-gap population for one unit's member OpenAlex ids: the
    attribution EXISTS, the store gates (window, work type, source kind)
    and the Pure DOI anti-join — authorship.aids_gap_predicate's exact
    population, minus the parts filter (parts=None only)."""
    return [
        OpenalexWork.institution_id == institution.id,
        attributed_to_any(_flat_aids(aids)),
        *store_gates(institution, year_range),
        not_in_pure(),
    ]


def _gap_pop_ids(session: AsyncSession, predicate: list[Any]):
    return session.scalars(select(OpenalexWork.w_id).where(*predicate))


def _has_volume_parent(parent_works: Any) -> bool:
    """True when the parent_works array names at least one volume parent
    (the JSONB containment `[{"rel": "volume"}]` twin: extra element keys
    allowed, non-object entries ignored)."""
    return any(isinstance(p, dict) and p.get("rel") == "volume" for p in (parent_works or []) or [])


def _gap_parts_counts(stub_rows: Sequence[Any]) -> dict[str, int]:
    """all/standalone/chapter/part counts over the stub rows. The stub
    fetch without a parts filter returns the whole gap population, so
    these equal `_store_gap_counts`' numbers: is_part is NOT NULL, so
    standalone = all - parts and part = parts - chapter."""
    all_ = len(stub_rows)
    parts = sum(1 for r in stub_rows if r.is_part)
    chapter = sum(1 for r in stub_rows if r.is_part and _has_volume_parent(r.parent_works))
    return {
        "all": all_,
        "standalone": all_ - parts,
        "chapter": chapter,
        "part": parts - chapter,
    }


def _chapter_rollup_from_stubs(stub_rows: Sequence[Any]) -> dict[str, Any]:
    """chapter_rollup twin computed over the stub rows: chapters_total is
    the chapter-kind row count, books group chapters by every volume
    parent entry (distinct titles), ordered by chapter count, name, id
    with a sample of titles."""
    books: dict[tuple[str, str], tuple[int, set[str]]] = {}
    chapters_total = 0
    for r in stub_rows:
        if not r.is_part or not _has_volume_parent(r.parent_works):
            continue
        chapters_total += 1
        for p in (r.parent_works or []) or []:
            if not (isinstance(p, dict) and p.get("rel") == "volume"):
                continue
            key = (str(p.get("id") or ""), str(p.get("name") or ""))
            chapters_, titles = books.setdefault(key, (0, set()))
            titles.add(r.title or "")
            books[key] = (chapters_ + 1, titles)
    aggregated = [
        (chapters_, parent_id, name, titles)
        for (parent_id, name), (chapters_, titles) in books.items()
    ]
    aggregated.sort(key=lambda t: (-t[0], t[2].lower(), t[1] or ""))
    ordered: list[dict[str, Any]] = [
        {
            "parent_id": parent_id or None,
            "name": str(name),
            "chapters": chapters_,
            "titles": sorted(t for t in titles if t),
        }
        for chapters_, parent_id, name, titles in aggregated
    ]
    return {
        "chapters_total": chapters_total,
        "books_total": len(ordered),
        "books": [
            {
                "parent_id": b["parent_id"],
                "name": b["name"],
                "chapters": b["chapters"],
                "sample": b["titles"][:CHAPTER_ROLLUP_SAMPLE],
            }
            for b in ordered[:CHAPTER_ROLLUP_BOOKS]
        ],
    }


async def _gap_stub_rows(
    session: AsyncSession,
    institution: Institution,
    aids: list[str],
    year_range: tuple[int, int] | None,
) -> Sequence[Any]:
    """Gap-population stub rows in exact serving order. The population
    discovery rides the orgunits covering index (index-only, no heap);
    only the surviving rows fetch title and parent_works from the heap."""
    pop = await _gap_pop_ids(session, _gap_predicates(institution, aids, year_range))
    pop_ids = sorted(pop.all())
    if not pop_ids:
        return []
    return (
        await session.execute(
            select(
                OpenalexWork.w_id,
                OpenalexWork.title,
                OpenalexWork.year,
                OpenalexWork.parent_works,
                OpenalexWork.is_part,
            )
            .where(
                OpenalexWork.institution_id == institution.id,
                # op("="), not ==: the generic eq commutes function calls,
                # which puts any() on the operator's left — a syntax error.
                OpenalexWork.w_id.op("=")(
                    func.any(bindparam("gap_pop", value=pop_ids, type_=ARRAY(SqlText)))
                ),
            )
            .order_by(
                OpenalexWork.year.desc().nulls_last(),
                func.lower(OpenalexWork.title).collate("C"),
            )
        )
    ).all()


async def _orgunit_gap_counts(
    session: AsyncSession,
    institution: Institution,
    aids: list[str],
    year_range: tuple[int, int] | None,
) -> dict[str, Any]:
    """Count-only gap card (`author_ids_openalex_only_counts` shape):
    lightweight stub columns instead of the four-filter count over the
    store, so the covering index does the population discovery and only
    part-kind rows' parents reach the heap."""
    if not _flat_aids(aids):
        return {
            "total": 0,
            "entries_total": 0,
            "items": [],
            "available": await local_store_ready(session, institution),
            "parts_counts": {},
        }
    if not await local_store_ready(session, institution):
        return _unavailable()
    pop = await _gap_pop_ids(session, _gap_predicates(institution, aids, year_range))
    pop_ids = sorted(pop.all())
    if not pop_ids:
        return {
            "total": 0,
            "entries_total": 0,
            "items": [],
            "available": True,
            "parts_counts": _gap_parts_counts([]),
        }
    stub_rows = (
        await session.execute(
            select(OpenalexWork.is_part, OpenalexWork.parent_works).where(
                OpenalexWork.institution_id == institution.id,
                OpenalexWork.w_id.op("=")(
                    func.any(bindparam("gap_pop", value=pop_ids, type_=ARRAY(SqlText)))
                ),
            )
        )
    ).all()
    parts_counts = _gap_parts_counts(stub_rows)
    return {
        "total": parts_counts["all"],
        "entries_total": 0,
        "items": [],
        "available": True,
        "parts_counts": parts_counts,
    }


async def _orgunit_gap_payload(
    session: AsyncSession,
    institution: Institution,
    aids: list[str],
    year_range: tuple[int, int] | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(openalex_only card, chapter rollup) for the unfiltered unit gap
    payloads: one stub fetch replaces the separate counts statement, the
    chapters count and the parents SQL rollup — the stub rows carry
    is_part and parent_works, so Python derives the same numbers and the
    books rollup over the chapter rows."""
    zero_chapters: dict[str, Any] = {"chapters_total": 0, "books_total": 0, "books": []}
    if not _flat_aids(aids):
        return (
            {
                "total": 0,
                "entries_total": 0,
                "items": [],
                "available": await local_store_ready(session, institution),
                "parts_counts": {},
            },
            zero_chapters,
        )
    if not await local_store_ready(session, institution):
        return _unavailable(), zero_chapters
    stub_rows = await _gap_stub_rows(session, institution, aids, year_range)
    if not stub_rows:
        return (
            {
                "total": 0,
                "entries_total": 0,
                "items": [],
                "available": True,
                "parts_counts": _gap_parts_counts([]),
            },
            zero_chapters,
        )
    parts_counts = _gap_parts_counts(stub_rows)
    chapters = _chapter_rollup_from_stubs(stub_rows)
    top_stubs, entries_total = _gap_entry_stubs(list(stub_rows))
    served_wids = sorted(
        {
            wid
            for stub in top_stubs
            for wid in ([stub["w_id"]] if stub["kind"] == "single" else stub["w_ids"])
        }
    )
    rows = (
        await session.execute(
            select(
                OpenalexWork.w_id,
                OpenalexWork.title,
                OpenalexWork.year,
                OpenalexWork.doi_normalized,
                OpenalexWork.oa_status,
                OpenalexWork.work_type,
                OpenalexWork.venue_issn_l,
                OpenalexWork.venue_name,
                OpenalexWork.authorships,
                OpenalexWork.parent_works,
                OpenalexWork.is_part,
            )
            .where(
                OpenalexWork.institution_id == institution.id, OpenalexWork.w_id.in_(served_wids)
            )
            .order_by(
                OpenalexWork.year.desc().nulls_last(), func.lower(OpenalexWork.title).collate("C")
            )
        )
    ).all()
    publishers = await journal_publisher_map(session, [r.venue_issn_l for r in rows])
    roster = await ut_roster_by_aids(
        session,
        institution,
        {
            aid.lower()
            for r in rows
            for entry in r.authorships or []
            if (aid := str((entry or {}).get("a") or ""))
        },
    )
    items = [
        {
            "title": r.title,
            "year": r.year,
            "doi": r.doi_normalized,
            "oa_status": r.oa_status,
            "work_type": r.work_type,
            "venue": r.venue_name,
            "openalex_id": r.w_id,
            "openalex_url": f"{OPENALEX_URL}/{r.w_id}",
            "authors": work_authors_of(r.authorships),
            "ut_authors": ut_authors_for_authorships(r.authorships, roster),
            "journal_issn_l": r.venue_issn_l,
            "journal_title": r.venue_name,
            "publisher_name": publishers.get(r.venue_issn_l),
            "parent_works": r.parent_works or [],
            "is_part": bool(r.is_part),
        }
        for r in rows
    ]
    await tag_pure_matches(
        session,
        institution,
        items,
        [
            {
                m["pure_uuid"]
                for entry in r.authorships or []
                if (m := roster.get(str((entry or {}).get("a") or "").lower()))
            }
            for r in rows
        ],
        check_own_doi=False,
    )
    entries, _ = await group_gap_entries(session, institution, items)
    return {
        "total": parts_counts["all"],
        "entries_total": entries_total,
        "items": entries[:GAP_ITEM_CAP],
        "available": True,
        "parts_counts": parts_counts,
    }, chapters


async def _build_unit_bundle(
    session: AsyncSession,
    institution: Institution,
    level: str,
    name: str,
    *,
    year_range: tuple[int, int] | None,
    sort: str,
    include_gaps: bool = True,
) -> tuple[Any, dict[str, Any] | None]:
    """The uncached unit bundle; returns (epoch, bundle)."""
    iid = institution.id
    require_confirmed = institution.require_confirmed_affiliation
    unit = (await _snapshot(session, institution)).get(level, {}).get(name)
    if unit is None:
        return await cache_epoch(session), None
    # Works-derived header counts come from the author-work edges (the
    # list's merge, applied to the one unit); attribute columns and the
    # APC rollups stay snapshot.
    unit = (await _scoped_units(session, institution, level, year_range, {name: unit}))[name]

    topics_by_unit = await _unit_topics(
        session, iid, level, require_confirmed, [name], TOPICS_PER_DETAIL
    )
    # Units whose members all lack a primary topic have no query rows at
    # all, so the key is simply absent (KeyError was a 500).
    topics = topics_by_unit.get(name, [])

    groups = None
    if level == "faculty":
        child = await search_orgunits(
            session,
            institution=institution,
            level="group",
            faculty=[name],
            sort="works",
            limit=MAX_LIMIT,
            include_facets=False,
            year_range=year_range,
        )
        groups = child["items"]

    membership = [*_author_base(iid, require_confirmed), unit_key(level) == name]

    # The unit's venues: distinct works per journal, window-bounded; the
    # admin ignore-list removes venues just like the author profile.
    ignored = get_settings().ignored_issns
    flags = (
        select(JournalFlags.issn_l, JournalFlags.deal_covered, JournalFlags.openaire_diamond)
        .where(JournalFlags.institution_id == iid)
        .subquery()
    )
    journal_stmt = (
        select(
            Work.journal_issn_l.label("issn_l"),
            Journal.title.label("title"),
            func.count(func.distinct(Work.pure_uuid)).label("n_works"),
            flags.c.deal_covered,
            oa_type_case(flags.c.deal_covered, flags.c.openaire_diamond).label("oa_type"),
            Journal.latest_quartile.label("quartile"),
        )
        .select_from(Author)
        .join(
            AuthorWork,
            unit_author_join(iid),
        )
        .join(
            Work,
            unit_work_join(iid),
        )
        .join(Journal, Journal.issn_l == Work.journal_issn_l)
        .join(flags, flags.c.issn_l == Journal.issn_l)
        .where(
            *membership,
            Work.retired_at.is_(None),
            *work_year_window(institution, year_range),
            work_type_not_excluded(Work.work_type),
            *([Journal.issn_l.not_in(sorted(set(ignored)))] if ignored else []),
        )
        .group_by(
            Work.journal_issn_l,
            Journal.issn_l,
            Journal.title,
            Journal.is_in_doaj,
            Journal.latest_quartile,
            flags.c.deal_covered,
            flags.c.openaire_diamond,
        )
        .order_by(func.count(func.distinct(Work.pure_uuid)).desc(), Work.journal_issn_l)
        .limit(JOURNAL_CAP)
    )

    # Member rows: the denormalized n_works answers by default; an active
    # range recomputes it from the stored work edges (the authors-list
    # convention, same aggregation as search_authors' scoped subquery —
    # edge population, confirmed gate unchanged). The diamond/gold count
    # has no snapshot column, so it always comes from those same edges in
    # this one statement: inside the range when one is active, else from
    # the edge population the snapshot count mirrors exactly (edges to
    # retired or excluded-type works are never stored).
    dg_count = func.count().filter(Work.oa_status.in_(DIAMOND_GOLD)).label("dg")
    edge_counts = None
    if year_range is not None:
        lo, hi = year_range
        edge_counts = (
            select(
                AuthorWork.author_pure_uuid.label("author_pure_uuid"),
                func.count().label("n"),
                dg_count,
            )
            .select_from(AuthorWork)
            .join(Work, unit_work_join(iid))
            .where(
                AuthorWork.institution_id == iid,
                Work.year.between(lo, hi),
                work_type_not_excluded(Work.work_type),
            )
            .group_by(AuthorWork.author_pure_uuid)
            .subquery()
        )
    else:
        edge_counts = (
            select(
                AuthorWork.author_pure_uuid.label("author_pure_uuid"),
                dg_count,
            )
            .select_from(AuthorWork)
            .join(Work, unit_work_join(iid))
            .where(
                AuthorWork.institution_id == iid,
                work_type_not_excluded(Work.work_type),
            )
            .group_by(AuthorWork.author_pure_uuid)
            .subquery()
        )
    n_col = func.coalesce(edge_counts.c.n, 0) if year_range is not None else Author.n_works
    share = case(
        (
            n_col >= AUTHOR_SHARE_MIN_WORKS,
            cast(func.coalesce(edge_counts.c.dg, 0), Numeric) / n_col,
        ),
        else_=None,
    ).label("oa_diamond_gold_share")
    author_stmt = select(
        Author.pure_uuid,
        Author.name,
        n_col.label("n_works"),
        Author.orcid,
        Author.primary_topic,
        share,
    ).where(*membership)
    author_stmt = author_stmt.outerjoin(
        edge_counts, edge_counts.c.author_pure_uuid == Author.pure_uuid
    )
    # share: share desc (authors below the minimum rank last via the NULL
    # and the works tiebreakers); works: the previous works-desc ordering.
    # The cap applies after the chosen ordering, so the card's toggle
    # refetches with the other sort key.
    if sort == "works":
        author_order = (n_col.desc(), func.lower(Author.name), Author.pure_uuid)
    else:
        author_order = (
            share.desc().nulls_last(),
            n_col.desc(),
            func.lower(Author.name),
            Author.pure_uuid,
        )
    author_stmt = author_stmt.order_by(*author_order).limit(AUTHOR_CAP)

    year_stmt = (
        select(Work.year, Work.oa_status, func.count().label("n"))
        .select_from(Author)
        .join(
            AuthorWork,
            unit_author_join(iid),
        )
        .join(
            Work,
            unit_work_join(iid),
        )
        .where(
            *membership,
            Work.retired_at.is_(None),
            *work_window(institution),
            work_type_not_excluded(Work.work_type),
        )
        .group_by(Work.year, Work.oa_status)
    )

    async def _q_journals(own: AsyncSession):
        return (await own.execute(journal_stmt)).all()

    async def _q_authors(own: AsyncSession):
        return (await own.execute(author_stmt)).all()

    async def _q_years(own: AsyncSession):
        return (await own.execute(year_stmt)).all()

    async def _q_aids(own: AsyncSession):
        return (await own.execute(select(Author.openalex_ids).where(*membership))).all()

    journal_rows, author_rows, year_rows, aid_rows = await together(
        session, [_q_journals, _q_authors, _q_years, _q_aids]
    )
    member_aids = [aid for (ids,) in aid_rows for aid in (ids or [])]
    by_year: dict[int, dict[str, int]] = {}
    for row in year_rows:
        bucket = by_year.setdefault(
            row.year, {"year": row.year, "total": 0, **empty_year_buckets()}
        )
        bucket["total"] += row.n
        if row.oa_status in YEAR_BUCKETS:
            bucket[row.oa_status] += row.n
    works_by_year = [
        {
            "year": year,
            "works_count": by_year[year]["total"],
            "works_count_source": "pure_canon",
            **{f"oa_{status}": by_year[year][status] for status in YEAR_BUCKETS},
        }
        for year in sorted(by_year, reverse=True)
    ]

    # Deal-covered output grouped by agreement, falling back to the
    # journal's publisher when the evidence carries no agreement label.
    # An active range narrows the work set (n_works and the euro sum both
    # describe the in-range works; the best-period evidence join itself is
    # unchanged).
    unit_works = (
        select(
            Work.pure_uuid.label("work_uuid"),
            Work.doi_normalized.label("doi"),
            Journal.publisher_name.label("publisher"),
        )
        .select_from(Author)
        .join(AuthorWork, unit_author_join(iid))
        .join(Work, unit_work_join(iid))
        .join(
            JournalFlags,
            (JournalFlags.institution_id == iid)
            & (JournalFlags.issn_l == Work.journal_issn_l)
            & JournalFlags.deal_covered.is_(True),
        )
        .outerjoin(Journal, Journal.issn_l == Work.journal_issn_l)
        .where(
            *membership,
            Work.retired_at.is_(None),
            *work_year_window(institution, year_range),
            work_type_not_excluded(Work.work_type),
        )
        .subquery()
    )
    ranked = (
        select(
            unit_works.c.work_uuid,
            unit_works.c.publisher,
            ApcEvidence.agreement.label("agreement"),
            ApcEvidence.euro.label("euro"),
            func.row_number()
            .over(
                partition_by=unit_works.c.work_uuid,
                order_by=(ApcEvidence.period.desc().nulls_last(), ApcEvidence.id.desc()),
            )
            .label("rn"),
        )
        .outerjoin(
            ApcEvidence,
            (ApcEvidence.institution_id == iid) & (ApcEvidence.doi == unit_works.c.doi),
        )
        .subquery()
    )
    best = (
        select(
            ranked.c.work_uuid,
            ranked.c.publisher,
            ranked.c.agreement,
            ranked.c.euro,
        )
        .where(ranked.c.rn == 1)
        .subquery()
    )
    label = func.coalesce(func.nullif(best.c.agreement, ""), best.c.publisher)

    async def _q_deal_usage(own: AsyncSession):
        return (
            await own.execute(
                select(
                    label.label("label"),
                    func.count().label("n_works"),
                    func.coalesce(func.sum(best.c.euro), 0).label("euro"),
                )
                .select_from(best)
                .where(label.is_not(None))
                .group_by(label)
                .order_by(func.count().desc(), label)
                .limit(DEAL_USAGE_CAP)
            )
        ).all()

    async def _q_partners(own: AsyncSession):
        return await top_partners_for_orgunit(own, institution, level, name, year_range)

    if include_gaps:

        async def _q_gaps(own: AsyncSession):
            return await _orgunit_gap_payload(own, institution, member_aids, year_range)

        usage_rows, partners, (openalex_only, chapters) = await together(
            session, [_q_deal_usage, _q_partners, _q_gaps]
        )
    else:

        async def _q_gaps_counts(own: AsyncSession):
            return await _orgunit_gap_counts(own, institution, member_aids, year_range)

        usage_rows, partners, openalex_only = await together(
            session, [_q_deal_usage, _q_partners, _q_gaps_counts]
        )
        chapters = {"chapters_total": 0, "books_total": 0, "books": []}

    bundle = {
        "unit": _item(unit, level, topics),
        "groups": groups,
        "journals": [
            {
                "issn_l": r.issn_l,
                "title": r.title,
                "n_works": r.n_works,
                "deal_covered": bool(r.deal_covered),
                "oa_type": r.oa_type,
                "quartile": r.quartile,
            }
            for r in journal_rows
        ],
        "authors": [
            {
                "pure_uuid": r.pure_uuid,
                "name": r.name,
                "n_works": r.n_works,
                "orcid": r.orcid,
                "primary_topic": r.primary_topic,
                "oa_diamond_gold_share": r.oa_diamond_gold_share,
            }
            for r in author_rows
        ],
        "works_by_year": works_by_year,
        "openalex_only": openalex_only,
        "chapter_rollup": chapters,
        "deal_usage": [
            {"label": r.label, "n_works": int(r.n_works), "euro": float(r.euro)} for r in usage_rows
        ],
        "top_partners": partners,
    }
    return await cache_epoch(session), bundle


async def orgunit_cris_gaps(
    session: AsyncSession,
    institution: Institution,
    level: str,
    name: str,
    *,
    year_range: tuple[int, int] | None = None,
    parts: list[str] | None = None,
) -> dict[str, Any] | None:
    """Lazy CRIS-gap + unfiltered chapter-rollup payload for one org unit."""
    iid = institution.id
    swr_key = ("orgunit_cris_gaps", iid, level, name, year_range, tuple(parts or ()))
    epoch = await cache_epoch(session)
    fresh, bundle = await swr_fetch(SWR_CACHE, swr_key, epoch)
    if fresh:
        return bundle
    if bundle is not None:
        swr_schedule(SWR_CACHE, swr_key, _unit_gaps_factory(iid, level, name, year_range, parts))
        return bundle
    epoch, bundle = await _build_unit_gaps(
        session, institution, level, name, year_range=year_range, parts=parts
    )
    if bundle is None:
        return None
    swr_put(SWR_CACHE, swr_key, epoch, bundle)
    return bundle


def _unit_gaps_factory(iid, level, name, year_range, parts):
    async def _factory():
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from ..db import get_engine

        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            inst = (await session.scalars(select(Institution).where(Institution.id == iid))).one()
            return await _build_unit_gaps(
                session, inst, level, name, year_range=year_range, parts=parts
            )

    return _factory


async def _build_unit_gaps(
    session: AsyncSession,
    institution: Institution,
    level: str,
    name: str,
    *,
    year_range: tuple[int, int] | None,
    parts: list[str] | None,
) -> tuple[Any, dict[str, Any] | None]:
    unit = (await _snapshot(session, institution)).get(level, {}).get(name)
    if unit is None:
        return await cache_epoch(session), None
    membership = [
        *_author_base(institution.id, institution.require_confirmed_affiliation),
        unit_key(level) == name,
    ]
    aid_rows = (await session.execute(select(Author.openalex_ids).where(*membership))).all()
    member_aids = [aid for (ids,) in aid_rows for aid in (ids or [])]

    if parts:
        # Parts-filtered CSV keeps the shared helpers: the parts predicate
        # touches parent_works, which the fast stub path does not filter.
        async def _q_gaps(own: AsyncSession):
            return await author_ids_openalex_only(
                own, institution, member_aids, year_range, parts=parts
            )

        async def _q_chapters(own: AsyncSession):
            return await chapter_rollup(
                own,
                institution,
                aids_gap_predicate(institution, member_aids, year_range),
                parts=None,
            )

        openalex_only, chapters = await together(session, [_q_gaps, _q_chapters])
    else:
        openalex_only, chapters = await _orgunit_gap_payload(
            session, institution, member_aids, year_range
        )
    return await cache_epoch(session), {
        "openalex_only": openalex_only,
        "chapter_rollup": chapters,
    }
