import json
import warnings
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from sqlalchemy import exc as sa_exc
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import InstitutionWorksStats, Journal, JournalScopeTag
from ...queries import cache_epoch
from ...vocab import GreenOa
from .. import funder_fit as funder_fit_mod
from ..cache import (
    FACET_CACHE,
    SNAPSHOT_CACHE,
    SNAPSHOT_TTL,
    cache_fetch,
    cache_put,
    digest,
)
from ..concurrency import together
from .classify import OA_TYPES
from .query import BaseQueryFilters, as_filter_list, base_query


def _norm_seq(v: str | Sequence[str] | None) -> tuple[str, ...] | None:
    parts = as_filter_list(v)
    return tuple(sorted(parts)) if parts else None


def oa_facet(counts: dict[str, int] | None) -> dict[str, int]:
    """oa_type counts in display order (most open first, the OaType member
    order); values the filtered set never observed stay absent."""
    src = counts or {}
    return {t.value: src[t.value] for t in OA_TYPES if src.get(t.value)}


#: Filter params that must sit at their default for the per-year fast
#: paths; q (falsy) and deal ("any") are checked separately.
_FAST_NULL_FILTERS = (
    "deal_id",
    "oa",
    "doaj",
    "has_apc",
    "preserved",
)

_FAST_EMPTY_FILTERS = (
    "quartile",
    "topic",
    "publisher",
    "oa_types",
    "green_oa",
    "pub_type",
    "languages",
    "license",
    "scope_tag",
    "funder_fit_value",
)


def default_explorer(params: dict[str, Any], *, has_works: bool = False) -> bool:
    """True when no search filter is active beyond the publication-year
    range and the eligibility toggles (and, untoggled, has_works): the
    filtered base is the bare corpus, which the per-year indexes answer
    directly (works facet, page-1 top-N)."""
    if params.get("q") or params.get("deal", "any") != "any":
        return False
    null_keys = _FAST_NULL_FILTERS + (("has_works",) if has_works else ())
    return all(params.get(k) is None for k in null_keys) and all(
        not params.get(k) for k in _FAST_EMPTY_FILTERS
    )


async def yearly_journal_works(
    session: AsyncSession, institution_id: int, *, active: bool = True, vouched: bool = True
) -> dict[str, list[tuple[int, int]]]:
    """In-range works per eligible journal per year: the pure_canon stats
    rows (works_count > 0) of the base_query population, one list of
    (year, count) per issn_l (~7k issns on the live corpus). Cached like
    the snapshots: the works facet and the institution_works top-N of any
    year range fold from it instead of a per-range SQL pass."""
    from journal_browser.services import search

    key = (
        "journals_yearly_works_v1",
        institution_id,
        digest(sorted(search.get_settings().ignored_issns)),
        await cache_epoch(session),
        active,
        vouched,
    )
    hit = await cache_fetch(SNAPSHOT_CACHE, key, SNAPSHOT_TTL)
    if hit is not None:
        return hit
    eligible = base_query(institution_id=institution_id, active=active, vouched=vouched).subquery()
    rows = (
        await session.execute(
            select(
                InstitutionWorksStats.issn_l,
                InstitutionWorksStats.year,
                InstitutionWorksStats.works_count,
            )
            .join(eligible, eligible.c.issn_l == InstitutionWorksStats.issn_l)
            .where(
                InstitutionWorksStats.institution_id == institution_id,
                InstitutionWorksStats.source == "pure_canon",
                InstitutionWorksStats.works_count > 0,
            )
        )
    ).all()
    out: dict[str, list[tuple[int, int]]] = {}
    for issn, year, count in rows:
        out.setdefault(issn, []).append((year, count))
    cache_put(SNAPSHOT_CACHE, key, out)
    return out


def _filtered_sig(p: dict[str, Any]) -> tuple:
    """The filters of a facet set as a hashable signature: what base_query
    receives, with defaults dropped and sequences sorted."""
    return tuple(
        sorted(
            (
                ("q", p.get("q") or None),
                (
                    "search_in",
                    p.get("search_in", "all") if p.get("search_in", "all") != "all" else None,
                ),
                ("deal", p.get("deal", "any") if p.get("deal", "any") != "any" else None),
                ("deal_id", p.get("deal_id")),
                ("oa", p.get("oa")),
                ("doaj", p.get("doaj")),
                ("quartile", _norm_seq(p.get("quartile"))),
                ("topic", _norm_seq(p.get("topic"))),
                ("publisher", _norm_seq(p.get("publisher"))),
                ("has_apc", p.get("has_apc")),
                ("has_works", p.get("has_works")),
                ("oa_types", tuple(sorted(p["oa_types"])) if p.get("oa_types") else None),
                ("green_oa", _norm_seq(p.get("green_oa"))),
                ("pub_type", _norm_seq(p.get("pub_type"))),
                ("languages", tuple(sorted(p["languages"])) if p.get("languages") else None),
                ("license", _norm_seq(p.get("license"))),
                ("scope_tag", _norm_seq(p.get("scope_tag"))),
                ("preserved", p.get("preserved")),
                (
                    "funder_struct",
                    json.dumps(p["funder_struct"], sort_keys=True)
                    if p.get("funder_struct")
                    else None,
                ),
                ("funder_fit_value", _norm_seq(p.get("funder_fit_value"))),
                # Global eligibility toggles, not facets: counts only change
                # when one is off, so the key carries them only then.
                ("active", None if p.get("active", True) else p.get("active")),
                ("vouched", None if p.get("vouched", True) else p.get("vouched")),
            )
        )
    )


async def _facet_key(session: AsyncSession, params: dict[str, Any], name: str) -> tuple[tuple, int]:
    """(cache key, TTL in seconds) of the entry `name` ("facets" or
    "total") for facet_counts' keyword parameters. An active publication-year
    range joins the key (inactive: (None, None) leaves the landing-view key
    untouched); the router clamps both bounds to the institution window, so
    the pair fully identifies the counts.

    A filter selection lasts a day like the landing view: the chips are a
    finite population, and a set that expired was rebuilt (0.8 to 1.4 s) at
    the first cold request every hour. A free-text query expires after an
    hour; that TTL is what bounds growth from arbitrary q combinations."""
    # Deferred get_settings keeps the search-module monkeypatch seam
    # (tests/test_admin_deals.py) live.
    from journal_browser.services import search

    sig = _filtered_sig(params)
    default_view = all(v is None for _, v in sig)
    key = (
        name,
        params["institution_id"],
        digest(sorted(search.get_settings().ignored_issns)),
        await cache_epoch(session),
        params.get("year_from"),
        params.get("year_to"),
        None if default_view else sig,
    )
    return key, 3600 if params.get("q") else 86400


async def filtered_total(
    session: AsyncSession,
    *,
    funder_struct: dict[str, Any] | None = None,
    **filters: Any,
) -> int:
    """The number of journals `filters` (base_query's parameters) pass,
    cached like their facet set: a page turn without facets used to count
    the whole base every time (0.7 s) for a number the harvest epoch
    already fixes. With has_works inactive the count is range-free (the
    year range narrows rows only through has_works), so it shares the
    landing-view cache entries."""
    if filters.get("has_works") is None and filters.get("year_from") is not None:
        filters = {**filters, "year_from": None, "year_to": None}
    params = {**filters, "funder_struct": funder_struct}
    key, ttl = await _facet_key(session, params, "total")
    hit = await cache_fetch(FACET_CACHE, key, ttl)
    if hit is None:
        # The facets pass over the same filters starts from this count,
        # so a warm facet entry answers without a second count query.
        fkey, fttl = await _facet_key(session, params, "facets")
        faceted = await cache_fetch(FACET_CACHE, fkey, fttl)
        if faceted is not None:
            return int(faceted[1])
        hit = (
            await session.scalar(select(func.count()).select_from(base_query(**filters).subquery()))
        ) or 0
        cache_put(FACET_CACHE, key, hit)
    return hit


async def facet_counts(
    session: AsyncSession,
    *,
    institution_id: int,
    q: str | None,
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
    funder_struct: dict[str, Any] | None = None,
    funder_fit_value: str | Sequence[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    active: bool = True,
    vouched: bool = True,
) -> tuple[dict[str, dict[str, int]], int]:
    """Facet counts over the query-filtered set. Each facet's own filter is
    excluded so a chip shows what selecting it would yield; all other active
    filters apply. The corpus cutoff always applies, and deal counts always
    reflect the scoped institution.

    The whole facet set is one pass over the filtered base (the flags join
    dominates): window counts feed the histograms so no statement references
    the base twice, and the topic explode keeps its own statement because
    expanding ~130k topic arrays costs more than every other facet combined.
    Only facets with an active own filter cost a second variant pass."""
    # Cache every facet set, not just the landing view: a fresh filtered
    # key costs ~1.5 s of aggregates per click. The harvest epoch sits in
    # the key, so a harvest invalidates every entry immediately (_facet_key
    # sets the TTL: a day for a filter selection, an hour for a free-text
    # query; the corpus itself is read-mostly between harvests).
    # Every keyword parameter shapes the counts, so the key is built from
    # all of them: a parameter added later joins it by itself.
    params = {name: value for name, value in locals().items() if name != "session"}
    cache_key, ttl = await _facet_key(session, params, "facets")
    hit = await cache_fetch(FACET_CACHE, cache_key, ttl)
    if hit is not None:
        return hit
    if year_from is not None and has_works is None and default_explorer(params):
        # With has_works inactive the range changes exactly one facet:
        # works. Serve the rest from the unscoped entry (built and cached
        # by the landing view) and derive works_true from the per-year
        # index — a few ms instead of a 1.4 s aggregate pass per range.
        unscoped_params: dict[str, Any] = {**params, "year_from": None, "year_to": None}
        unscoped, total = await facet_counts(session, **unscoped_params)
        idx = await yearly_journal_works(session, institution_id, active=active, vouched=vouched)
        hi = year_to if year_to is not None else 9999
        works_true = sum(
            1 for yrs in idx.values() if any(year_from <= y <= hi and c > 0 for y, c in yrs)
        )
        facets = dict(unscoped)
        facets["works"] = {"true": works_true, "false": total - works_true}
        cache_put(FACET_CACHE, cache_key, (facets, total))
        return facets, total
    defaults: BaseQueryFilters = {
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
        # Funder-fit tier column only for a structured funder (text-only
        # funders get no facet: every journal is untiered).
        "funder_fit": funder_fit_mod.policy_structured(funder_struct),
        "funder_fit_value": funder_fit_value,
        "year_from": year_from,
        "year_to": year_to,
        "active": active,
        "vouched": vouched,
    }

    def base_sub(**override: Any) -> Any:
        return base_query(**{**defaults, **override}).subquery()

    def variant_sub(*drop: str) -> Any:
        """The filtered base minus the dropped facet's own filter."""
        restore: dict[str, Any] = {"deal": "any"}
        return base_sub(**{k: restore.get(k) for k in drop})

    async def _flag_counts(own: AsyncSession, sub: Any, *conds: Any) -> tuple[int, list[int]]:
        row = (
            await own.execute(
                select(
                    func.count(),
                    *[func.count().filter(c).label(f"c{i}") for i, c in enumerate(conds)],
                ).select_from(sub)
            )
        ).one()
        return int(row[0] or 0), [int(v or 0) for v in row[1:]]

    def _topic_counts(sub: Any) -> Any:
        """Top-15 topic histogram as its own statement: exploding ~130k topic
        arrays dwarfs the other aggregates, so it must not inflate the shared
        aggregate statement for every request. Implicit LATERAL (valid
        PostgreSQL); the caller silences the lint."""
        elems = func.jsonb_array_elements(
            func.coalesce(Journal.topics, text("'[]'::jsonb"))
        ).table_valued("value", name="t")
        inner = (
            select(
                elems.c.value.op("->>")("display_name").label("k"),
                func.count().label("n"),
            )
            .select_from(sub, Journal, elems)
            .where(Journal.issn_l == sub.c.issn_l)
            .group_by(text("1"))
            .order_by(text("2 DESC"))
            .limit(15)
            .subquery()
        )
        return select(
            func.jsonb_agg(func.jsonb_build_array(inner.c.k, inner.c.n))
        ).scalar_subquery()

    async def _license_facet(own: AsyncSession, sub: Any) -> dict[str, int]:
        """DOAJ license histogram (top 10) as its own statement: exploding
        the license arrays keeps the shared aggregate lean, same split as
        the topic facet."""
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore", message=".*cartesian product.*", category=sa_exc.SAWarning
            )
            elems = func.jsonb_array_elements_text(
                func.coalesce(Journal.doaj_licenses, text("'[]'::jsonb"))
            ).table_valued("value", name="lic")
            counts = (
                await own.execute(
                    select(elems.c.value.label("k"), func.count().label("n"))
                    .select_from(sub, Journal, elems)
                    .where(Journal.issn_l == sub.c.issn_l)
                    .group_by(text("1"))
                    .order_by(text("2 DESC"))
                    .limit(10)
                )
            ).all()
        return {row.k: int(row.n) for row in counts}

    async def _topic_facet(own: AsyncSession, sub: Any) -> dict[str, int]:
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore", message=".*cartesian product.*", category=sa_exc.SAWarning
            )
            topics = (await own.execute(select(_topic_counts(sub)))).scalar_one()
        return {k: int(n) for k, n in (topics or [])}

    async def _scope_tag_facet(own: AsyncSession, sub: Any) -> dict[str, int]:
        """GLiClass scope-label histogram (top 15): a plain join over the
        small journal_scope_tags table, so it shares the license facet's
        own-statement split."""
        counts = (
            await own.execute(
                select(JournalScopeTag.label.label("k"), func.count().label("n"))
                .select_from(sub, JournalScopeTag)
                .where(JournalScopeTag.issn_l == sub.c.issn_l)
                .group_by(text("1"))
                .order_by(text("2 DESC"))
                .limit(15)
            )
        ).all()
        return {row.k: int(row.n) for row in counts}

    base = base_sub()
    # One pass over the join: window counts turn the histograms into plain
    # aggregates, so the base is evaluated exactly once with no multi-reference
    # materialization (a shared CTE scanned per aggregate measured ~3x this).
    # apc_any is a select-list column for the same reason the old apc_evidence
    # exists-subquery was: inside a count FILTER it correlates per row (~730ms);
    # as a column the planner uses one semi-join (~40ms).
    counted = (
        select(
            base,
            func.count().over(partition_by=base.c.oa_type).label("oa_n"),
            func.count().over(partition_by=base.c.publisher_name).label("pub_n"),
            func.count().over(partition_by=base.c.pub_type).label("pt_n"),
            func.count().over(partition_by=base.c.language).label("lang_n"),
        )
        .select_from(base)
        .subquery()
    )
    main_stmt = select(
        func.count().label("total"),
        func.count().filter(counted.c.deal_covered.is_(True)).label("covered"),
        func.count().filter(counted.c.is_oa.is_(True)).label("oa_true"),
        func.count().filter(counted.c.is_in_doaj.is_(True)).label("doaj_true"),
        func.count().filter(counted.c.quartile == "Q1").label("q1"),
        func.count().filter(counted.c.quartile == "Q2").label("q2"),
        func.count().filter(counted.c.quartile == "Q3").label("q3"),
        func.count().filter(counted.c.quartile == "Q4").label("q4"),
        func.count().filter(counted.c.apc_any).label("apc_true"),
        func.count().filter(counted.c.works > 0).label("works_true"),
        func.jsonb_object_agg(counted.c.oa_type, counted.c.oa_n).label("oa_type_counts"),
        func.jsonb_object_agg(counted.c.pub_type, counted.c.pt_n)
        .filter(counted.c.pub_type.is_not(None))
        .label("pub_type_counts"),
        func.jsonb_object_agg(counted.c.language, counted.c.lang_n)
        .filter(counted.c.language.is_not(None))
        .label("language_counts"),
        func.jsonb_object_agg(counted.c.publisher_name, counted.c.pub_n)
        .filter(counted.c.publisher_name.is_not(None))
        .label("publisher_counts"),
        func.count().filter(counted.c.green_oa == GreenOa.SUBMITTED).label("green_submitted"),
        func.count().filter(counted.c.green_oa == GreenOa.ACCEPTED).label("green_accepted"),
        func.count().filter(counted.c.green_oa == GreenOa.PUBLISHED).label("green_published"),
        func.count().filter(counted.c.green_oa == GreenOa.NONE).label("green_none"),
        func.count().filter(counted.c.preserved).label("preserved_true"),
    ).select_from(counted)

    async def _run_main(own: AsyncSession) -> Any:
        return (await own.execute(main_stmt)).one()

    tasks: list[tuple[str, Callable[[AsyncSession], Awaitable[Any]]]] = [
        ("main", _run_main),
        (
            "topic",
            lambda own: _topic_facet(own, variant_sub("topic") if as_filter_list(topic) else base),
        ),
        (
            "license",
            lambda own: _license_facet(
                own, variant_sub("license") if as_filter_list(license) else base
            ),
        ),
        (
            "scope_tag",
            lambda own: _scope_tag_facet(
                own, variant_sub("scope_tag") if as_filter_list(scope_tag) else base
            ),
        ),
    ]

    # Active own filters need a variant pass (chip shows what selecting it
    # would yield under the remaining filters); inactive facets keep the
    # base counts computed above.
    if deal != "any":

        async def _run_deal(own: AsyncSession) -> dict[str, int]:
            d = variant_sub("deal")
            d_total, (d_covered,) = await _flag_counts(own, d, d.c.deal_covered.is_(True))
            return {"covered": d_covered, "not_covered": d_total - d_covered}

        tasks.append(("deal_coverage", _run_deal))
    if oa is not None:

        async def _run_oa(own: AsyncSession) -> dict[str, int]:
            o = variant_sub("oa")
            o_total, (o_true,) = await _flag_counts(own, o, o.c.is_oa.is_(True))
            return {"true": o_true, "false": o_total - o_true}

        tasks.append(("oa", _run_oa))
    if doaj is not None:

        async def _run_doaj(own: AsyncSession) -> dict[str, int]:
            dj = variant_sub("doaj")
            dj_total, (dj_true,) = await _flag_counts(own, dj, dj.c.is_in_doaj.is_(True))
            return {"true": dj_true, "false": dj_total - dj_true}

        tasks.append(("doaj", _run_doaj))
    active_quartiles = [
        q for q in (as_filter_list(quartile) or []) if q in {"Q1", "Q2", "Q3", "Q4"}
    ]
    if active_quartiles:

        async def _run_quartile(own: AsyncSession) -> dict[str, int]:
            qt = variant_sub("quartile")
            _qt_total, (w1, w2, w3, w4) = await _flag_counts(
                own,
                qt,
                qt.c.quartile == "Q1",
                qt.c.quartile == "Q2",
                qt.c.quartile == "Q3",
                qt.c.quartile == "Q4",
            )
            return {"Q1": w1, "Q2": w2, "Q3": w3, "Q4": w4}

        tasks.append(("quartile", _run_quartile))
    if oa_types:

        async def _run_oa_type(own: AsyncSession) -> dict[str, int]:
            ot = base_sub(oa_types=None)
            counted_ot = (
                select(ot, func.count().over(partition_by=ot.c.oa_type).label("n"))
                .select_from(ot)
                .subquery()
            )
            counts = (
                await own.execute(
                    select(func.jsonb_object_agg(counted_ot.c.oa_type, counted_ot.c.n))
                )
            ).scalar_one()
            return oa_facet(counts)

        tasks.append(("oa_type", _run_oa_type))
    if as_filter_list(pub_type):

        async def _run_pub_type(own: AsyncSession) -> dict[str, int]:
            pt = base_sub(pub_type=None)
            counted_pt = (
                select(pt, func.count().over(partition_by=pt.c.pub_type).label("n"))
                .select_from(pt)
                .subquery()
            )
            counts = (
                await own.execute(
                    select(
                        func.jsonb_object_agg(counted_pt.c.pub_type, counted_pt.c.n).filter(
                            counted_pt.c.pub_type.is_not(None)
                        )
                    )
                )
            ).scalar_one()
            return dict(sorted((counts or {}).items(), key=lambda kv: (-kv[1], kv[0])))

        tasks.append(("pub_type", _run_pub_type))
    if languages:

        async def _run_language(own: AsyncSession) -> dict[str, int]:
            lt = base_sub(languages=None)
            counted_lt = (
                select(lt, func.count().over(partition_by=lt.c.language).label("n"))
                .select_from(lt)
                .subquery()
            )
            counts = (
                await own.execute(
                    select(
                        func.jsonb_object_agg(counted_lt.c.language, counted_lt.c.n).filter(
                            counted_lt.c.language.is_not(None)
                        )
                    )
                )
            ).scalar_one()
            return dict(sorted((counts or {}).items(), key=lambda kv: (-kv[1], kv[0])))

        tasks.append(("language", _run_language))
    if as_filter_list(publisher):

        async def _run_publisher(own: AsyncSession) -> dict[str, int]:
            pb = base_sub(publisher=None)
            counted_pb = (
                select(pb, func.count().over(partition_by=pb.c.publisher_name).label("n"))
                .select_from(pb)
                .subquery()
            )
            counts = (
                await own.execute(
                    select(
                        func.jsonb_object_agg(counted_pb.c.publisher_name, counted_pb.c.n).filter(
                            counted_pb.c.publisher_name.is_not(None)
                        )
                    )
                )
            ).scalar_one()
            # Payload bound: the UI shows the top 15 sorted by count, then name.
            return dict(sorted((counts or {}).items(), key=lambda kv: (-kv[1], kv[0]))[:15])

        tasks.append(("publisher", _run_publisher))
    if has_apc is not None:

        async def _run_apc(own: AsyncSession) -> dict[str, int]:
            apc = base_sub(has_apc=None)
            apc_total, (apc_true,) = await _flag_counts(own, apc, apc.c.apc_any)
            return {"true": apc_true, "false": apc_total - apc_true}

        tasks.append(("apc", _run_apc))
    if has_works is not None:

        async def _run_works(own: AsyncSession) -> dict[str, int]:
            wk = variant_sub("has_works")
            wk_total, (wk_true,) = await _flag_counts(own, wk, wk.c.works > 0)
            return {"true": wk_true, "false": wk_total - wk_true}

        tasks.append(("works", _run_works))
    if preserved is not None:

        async def _run_preserved(own: AsyncSession) -> dict[str, int]:
            pr = variant_sub("preserved")
            pr_total, (pr_true,) = await _flag_counts(own, pr, pr.c.preserved)
            return {"true": pr_true, "false": pr_total - pr_true}

        tasks.append(("preserved", _run_preserved))
    if as_filter_list(green_oa):

        async def _run_green_oa(own: AsyncSession) -> dict[str, int]:
            g = variant_sub("green_oa")
            _g_total, (g_s, g_a, g_p, g_n) = await _flag_counts(
                own,
                g,
                g.c.green_oa == GreenOa.SUBMITTED,
                g.c.green_oa == GreenOa.ACCEPTED,
                g.c.green_oa == GreenOa.PUBLISHED,
                g.c.green_oa == GreenOa.NONE,
            )
            return {"submitted": g_s, "accepted": g_a, "published": g_p, "none": g_n}

        tasks.append(("green_oa", _run_green_oa))
    if defaults["funder_fit"]:
        # Funder_fit has an own filter like any facet: chip counts must
        # reflect what selecting a tier would yield, so an active tier
        # recomputes on a variant without it; otherwise the base counts
        # are final. Either way one dedicated pass keeps the shared
        # aggregate untouched.
        async def _run_funder_fit(own: AsyncSession) -> dict[str, int]:
            ff = base_sub(
                **({"funder_fit_value": None} if as_filter_list(funder_fit_value) else {})
            )
            counted_ff = (
                select(ff, func.count().over(partition_by=ff.c.funder_fit).label("n"))
                .select_from(ff)
                .subquery()
            )
            counts = (
                await own.execute(
                    select(func.jsonb_object_agg(counted_ff.c.funder_fit, counted_ff.c.n))
                )
            ).scalar_one()
            return dict(counts or {})

        tasks.append(("funder_fit", _run_funder_fit))

    raw_results = await together(session, [fn for _, fn in tasks])
    results = dict(zip([name for name, _ in tasks], raw_results, strict=True))
    row = results["main"]
    total = int(row.total or 0)

    def split(n: Any) -> tuple[int, int]:
        t = int(n or 0)
        return t, total - t

    covered, not_covered = split(row.covered)
    oa_true, oa_false = split(row.oa_true)
    doaj_true, doaj_false = split(row.doaj_true)
    apc_true, apc_false = split(row.apc_true)
    works_true, works_false = split(row.works_true)
    preserved_true = int(row.preserved_true or 0)
    facets: dict[str, dict[str, int]] = {
        "deal_coverage": results.get(
            "deal_coverage", {"covered": covered, "not_covered": not_covered}
        ),
        "oa": results.get("oa", {"true": oa_true, "false": oa_false}),
        "doaj": results.get("doaj", {"true": doaj_true, "false": doaj_false}),
        "quartile": results.get(
            "quartile",
            {
                "Q1": int(row.q1 or 0),
                "Q2": int(row.q2 or 0),
                "Q3": int(row.q3 or 0),
                "Q4": int(row.q4 or 0),
            },
        ),
        "apc": results.get("apc", {"true": apc_true, "false": apc_false}),
        "works": results.get("works", {"true": works_true, "false": works_false}),
        "license": results.get("license", {}),
        # Model-derived scope labels (top 15 by count); an empty table
        # (job not yet run) yields an empty group, which the panel hides.
        "scope_tag": results.get("scope_tag", {}),
        "preserved": results.get(
            "preserved", {"true": preserved_true, "false": total - preserved_true}
        ),
        "oa_type": results.get("oa_type", oa_facet(row.oa_type_counts)),
        # Venue type distribution, sorted by count then name like publisher.
        "pub_type": results.get(
            "pub_type",
            dict(sorted((row.pub_type_counts or {}).items(), key=lambda kv: (-kv[1], kv[0]))),
        ),
        # Language distribution, sorted by count then code like pub_type.
        "language": results.get(
            "language",
            dict(sorted((row.language_counts or {}).items(), key=lambda kv: (-kv[1], kv[0]))),
        ),
        "green_oa": results.get(
            "green_oa",
            {
                "submitted": int(row.green_submitted or 0),
                "accepted": int(row.green_accepted or 0),
                "published": int(row.green_published or 0),
                "none": int(row.green_none or 0),
            },
        ),
        # Payload bound: top 15 by count, then name (matches the old SQL LIMIT).
        "publisher": results.get(
            "publisher",
            dict(sorted((row.publisher_counts or {}).items(), key=lambda kv: (-kv[1], kv[0]))[:15]),
        ),
        "topic": results["topic"],
    }
    if "funder_fit" in results:
        facets["funder_fit"] = results["funder_fit"]
    cache_put(FACET_CACHE, cache_key, (facets, total))
    return facets, total
