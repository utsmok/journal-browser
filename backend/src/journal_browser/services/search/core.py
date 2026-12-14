from collections.abc import Sequence
from typing import Any

from sqlalchemy import Numeric, String, cast, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import Journal
from ...queries import cache_epoch
from ...vocab import GreenOa
from ..cache import FACET_CACHE, SNAPSHOT_TTL, cache_fetch, cache_put, digest
from ..concurrency import together
from ..funder_fit import JournalFacts, compute_funder_fit
from .cursors import encode_cursor, parse_cursor
from .facets import default_explorer, facet_counts, filtered_total, yearly_journal_works
from .query import NUMERIC_SORTS, SortKey, attach_apc_display, base_query, sort_order


def _is_default_browse(filters: dict[str, Any]) -> bool:
    """The plain browse request (no filter beyond the publication-year
    range and the eligibility toggles): the only request shape the page-1
    cache and the yearly top-N fast path serve."""
    return default_explorer(filters, has_works=True)


async def search_journals(
    session: AsyncSession,
    *,
    institution_id: int,
    q: str | None = None,
    search_in: str = "all",
    deal: str = "any",
    deal_id: int | None = None,
    oa: bool | None = None,
    doaj: bool | None = None,
    quartile: str | Sequence[str] | None = None,
    topic: str | Sequence[str] | None = None,
    publisher: str | Sequence[str] | None = None,
    has_apc: bool | None = None,
    has_works: bool | None = None,
    oa_types: list[str] | None = None,
    green_oa: GreenOa | str | Sequence[GreenOa | str] | None = None,
    pub_type: str | Sequence[str] | None = None,
    languages: list[str] | None = None,
    license: str | Sequence[str] | None = None,
    scope_tag: str | Sequence[str] | None = None,
    preserved: bool | None = None,
    sort: SortKey = "relevance",
    dir: str | None = None,
    cursor: str | None = None,
    limit: int = 20,
    include_facets: bool = True,
    funder_struct: dict[str, Any] | None = None,
    funder_fit: str | Sequence[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    active: bool = True,
    vouched: bool = True,
) -> dict[str, Any]:
    # Kwargs bag forwarded to base_query/facet_counts; Any value type keeps
    # the **-unpack out of ty's per-key argument checks (the bag is keyed).
    filters: dict[str, Any] = {
        "institution_id": institution_id,
        "q": q,
        "search_in": search_in,
        "deal": deal,
        "deal_id": deal_id,
        "oa": oa,
        "doaj": doaj,
        "quartile": quartile,
        "topic": topic,
        "publisher": publisher,
        "has_apc": has_apc,
        "has_works": has_works,
        "oa_types": oa_types,
        "green_oa": green_oa,
        "pub_type": pub_type,
        "languages": languages,
        "license": license,
        "scope_tag": scope_tag,
        "preserved": preserved,
        "funder_fit_value": funder_fit,
        "year_from": year_from,
        "year_to": year_to,
        "active": active,
        "vouched": vouched,
    }
    # Default page-1 requests (the landing/browse view) cache the whole
    # response: the harvest epoch, the ignore list and the request shape
    # (sort, dir, limit, range, toggles, funder) rebuild an identical
    # page, which used to cost ~300-800 ms of SQL on every landing.
    page1_key = None
    if _is_default_browse(filters) and cursor is None:
        # Deferred get_settings keeps the search-module monkeypatch seam
        # (tests/test_admin_deals.py) live, like base_query.
        from journal_browser.services import search

        resolved_dir = dir or (
            "asc" if sort in ("title", "publisher", "quartile", "topic") else "desc"
        )
        page1_key = (
            "journals_page1_v1",
            institution_id,
            digest(sorted(search.get_settings().ignored_issns)),
            await cache_epoch(session),
            sort,
            resolved_dir,
            limit,
            include_facets,
            year_from,
            year_to,
            active,
            vouched,
            digest(funder_struct),
        )
        hit = await cache_fetch(FACET_CACHE, page1_key, SNAPSHOT_TTL)
        if hit is not None:
            return hit

    fuzzy = False
    top_issns: list[str] | None = None
    if (
        page1_key is not None
        and sort == "institution_works"
        and dir in (None, "desc")
        and year_from is not None
    ):
        # Top-N fast path for a ranged default browse: score the per-year
        # index in Python and fetch only the limit+1 winners by primary
        # key instead of ordering the whole corpus. Only when the index
        # alone can prove the top set (>= limit+1 journals with in-range
        # works): a fixture seeding journal_flags without stats rows must
        # fall through to the real query.
        idx = await yearly_journal_works(session, institution_id, active=active, vouched=vouched)
        hi = year_to if year_to is not None else 9999
        scored = [
            (s, issn)
            for issn, yrs in idx.items()
            if (s := sum(c for y, c in yrs if year_from <= y <= hi)) > 0
        ]
        # Both keys descending, matching ORDER BY works DESC, issn_l DESC.
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        if len(scored) >= limit + 1:
            top_issns = [issn for _, issn in scored[: limit + 1]]
    stmt = base_query(**filters)
    if top_issns is not None:
        stmt = stmt.where(Journal.issn_l.in_(top_issns))
    subq = stmt.subquery()
    # The count is only needed when facets will not supply it (page turns)
    # or the fuzzy fallback fired. Zero-hit detection is a LIMIT 1 probe:
    # a full count to learn "empty" costs a whole base pass before the
    # fuzzy retry even starts.
    need_total = not include_facets
    if q and q.strip():
        hit = await session.scalar(select(1).select_from(subq).limit(1))
        if hit is None:
            fuzzy = True
            subq = base_query(**filters, fuzzy=True).subquery()
            need_total = True
    order_col, direction = sort_order(sort, subq, dir)
    if dir in ("asc", "desc"):
        direction = dir
    tiebreak = subq.c.issn_l
    keyset = parse_cursor(cursor)
    # The cursor value type must match the ordering expression: numeric
    # sorts compare against Numeric, text sorts against String.
    value_cast = Numeric if sort in NUMERIC_SORTS else String

    if direction == "desc":
        page_q = select(subq).order_by(order_col.desc(), tiebreak.desc())
        if keyset:
            page_q = page_q.where(
                tuple_(order_col, tiebreak) < tuple_(cast(keyset[0], value_cast), keyset[1])
            )
    else:
        page_q = select(subq).order_by(order_col.asc(), tiebreak.asc())
        if keyset:
            page_q = page_q.where(
                tuple_(order_col, tiebreak) > tuple_(cast(keyset[0], value_cast), keyset[1])
            )
    # The labeled copy of the ordering expression becomes the cursor value:
    # Postgres itself computed it, so it matches the sort collation exactly
    # (Python .lower() and SQL lower() diverge on non-ASCII under C locale).
    page_q = page_q.add_columns(order_col.label("cursor_value"))

    total: int | None = None
    if need_total and fuzzy:
        # The fuzzy retry counts its own, wider set: the cached count is
        # the exact query's.

        async def _fetch_total(own: AsyncSession) -> int:
            return (await own.scalar(select(func.count()).select_from(subq))) or 0

        async def _fetch_rows(own: AsyncSession) -> list[Any]:
            return list((await own.execute(page_q.limit(limit + 1))).all())

        total, rows = await together(session, [_fetch_total, _fetch_rows])
    else:
        if need_total:
            # A page turn without facets: the count of the filter set,
            # cached like its facets instead of counted on every turn.
            total = await filtered_total(session, funder_struct=funder_struct, **filters)
        rows = (await session.execute(page_q.limit(limit + 1))).all()
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        value = last._mapping["cursor_value"]
        if value is None:  # only the topic sort orders on a nullable column
            value = ""
        next_cursor = encode_cursor(
            float(value) if isinstance(value, (int, float)) else value, last.issn_l
        )

    items = []
    for row in rows:
        item = dict(row._mapping)
        item.pop("cursor_value", None)
        item["twoyr_mean_citedness"] = (
            float(item.pop("twoyr")) if item.get("twoyr") is not None else None
        )
        item.pop("rank", None)
        items.append(item)

    # Most-recent OpenAPC period per journal for the page only (<= limit
    # rows); one extra keyed query beats a lateral join on every page.
    if rows:
        await attach_apc_display(session, items)

    # Funder fit: the tier engine runs in Python on the page rows; oa_type
    # and deal_covered are already in each item, one keyed query fetches
    # the Jisc green-route columns. funder_struct=None leaves the field off.
    if funder_struct is not None and items:
        jrows = await session.execute(
            select(
                Journal.issn_l,
                Journal.jisc_oa_prohibited,
                Journal.jisc_allows_sa_submitted,
                Journal.jisc_allows_sa_accepted,
                Journal.jisc_allows_sa_published,
            ).where(Journal.issn_l.in_([i["issn_l"] for i in items]))
        )
        jf = {r.issn_l: r for r in jrows}
        for item in items:
            j = jf.get(item["issn_l"])
            fit = compute_funder_fit(
                funder_struct,
                JournalFacts(
                    oa_type=item["oa_type"],
                    prohibited=j.jisc_oa_prohibited if j else None,
                    sa_submitted=j.jisc_allows_sa_submitted if j else None,
                    sa_accepted=j.jisc_allows_sa_accepted if j else None,
                    sa_published=j.jisc_allows_sa_published if j else None,
                    deal_covered=bool(item["deal_covered"]),
                    publisher_name=item["publisher_name"],
                ),
            )
            item["funder_fit"] = {"status": fit.status, "reasons": fit.reasons}

    # Facets only depend on the filter set, never on cursor/page/sort — page
    # turns skip the aggregate and pass the count through instead.
    if include_facets:
        facets, facet_total = await facet_counts(session, funder_struct=funder_struct, **filters)
    else:
        # Facets skipped: need_total was True, so total is already the
        # computed count and facet_total mirrors it.
        facets, facet_total = {}, total or 0
    result = {
        "items": items,
        # The facet base aggregate counts the identical filter set; the only
        # divergence is the fuzzy retry (facets reflect the exact query), so
        # a fuzzy response reports the fuzzy subquery's own count. total is
        # None exactly when the facets will supply the identical number.
        "total": int(total if total is not None else facet_total),
        "next_cursor": next_cursor,
        "fuzzy": fuzzy,
        "facets": facets,
    }
    if page1_key is not None:
        cache_put(FACET_CACHE, page1_key, result)
    return result
