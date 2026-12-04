"""Cited-works facet counts: one aggregate per dimension, each leaving
its own filter out, capped at FACET_CAP entries, most counted first."""

from dataclasses import replace
from typing import Any

from sqlalchemy import and_, case, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    NO_PUBLISHER_ID,
    Author,
    AuthorWork,
    CitedReferenceFact,
    CitedReferenceRollup,
    CitedWorkUnit,
    OpenalexPublisher,
)
from ...queries import work_type_normalized
from ...schemas import FacetCount
from .common import _cw_name_sq, _journal_title_sq
from .filters import (
    author_joins,
    can_use_rollup,
    conditions,
    deal_value_expr,
    lic_value_expr,
    oa_case_expr,
    read_value_expr,
    rollup_conditions,
)

#: Facet entries per dimension.
FACET_CAP = 200

_ROLLUP_DIMS = frozenset(
    {"pub", "imprint", "stype", "wtype", "oa", "lic", "field", "deal", "read", "lang", "ctype"}
)


def _value_expr(dim: str) -> Any:
    fact = CitedReferenceFact
    if dim == "pub":
        return func.coalesce(fact.top_publisher_id, "none")
    if dim == "imprint":
        return func.coalesce(fact.host_org_id, "none")
    if dim == "src":
        return func.coalesce(fact.source_id, "none")
    if dim == "stype":
        return func.coalesce(fact.source_type, "none")
    if dim == "wtype":
        return func.coalesce(fact.work_type, "none")
    if dim == "oa":
        return oa_case_expr(fact.oa_status)
    if dim == "lic":
        return lic_value_expr(fact.best_oa_license)
    if dim == "field":
        return func.coalesce(fact.field, "none")
    if dim == "deal":
        return deal_value_expr()
    if dim == "read":
        return read_value_expr()
    if dim == "lang":
        return func.coalesce(fact.language, "none")
    if dim == "ctype":
        return func.coalesce(work_type_normalized(fact.citing_work_type), "none")
    raise ValueError(f"unknown facet dimension: {dim}")


def _label_expr(dim: str, value: Any, cw_name: Any, jn_title: Any) -> Any:
    """Display name of a facet value; publisher and imprint names come
    from the lineage cache when the facts copy is null, journal names
    from the journals table. The no-publisher bundle and the null-id
    unknown row get their fixed labels. `cw_name` and `jn_title` are the
    columns of the narrow cited-work / journal subqueries the statement
    joins, not the base tables."""
    fact = CitedReferenceFact
    if dim == "pub":
        op = OpenalexPublisher
        return case(
            (value == NO_PUBLISHER_ID, "No publisher"),
            else_=func.coalesce(op.display_name, fact.top_publisher_name, "Unknown publisher"),
        )
    if dim == "imprint":
        op = OpenalexPublisher
        # The label follows the facet's own value: the publisher table
        # for P-ids, the cited work's source display name for the
        # no-publisher bundle (host_org_id is a source id there).
        return case(
            (
                fact.top_publisher_id == NO_PUBLISHER_ID,
                func.coalesce(cw_name, fact.host_org_name, value),
            ),
            else_=func.coalesce(op.display_name, fact.host_org_name, "Unknown imprint"),
        )
    if dim == "src":
        return func.coalesce(jn_title, cw_name, value)
    return value


def _facet_target(unit: str) -> Any | None:
    """The per-row identity a unit count must stay distinct on, or None
    for `references` (the facts are already unique rows)."""
    fact = CitedReferenceFact
    if unit == "references":
        return None
    if unit == "cited":
        return func.coalesce(fact.resolved_w_id, fact.cited_w_id)
    if unit == "citing":
        return fact.pure_uuid
    if unit == "authors":
        return Author.pure_uuid
    raise ValueError(f"unknown unit: {unit}")


def _units_pairs_sq(institution: Any, filters: Any, *, with_author: bool = False) -> Any:
    """Distinct (citing work, unit) pairs from cited_work_units at the
    filter's level, restricted to the units filter when one is active
    (the dimension's own filter is dropped by the caller for the units
    facet). With `with_author`, one row per (work, unit, author): the
    authors unit counts the author behind each pair."""
    cols = [CitedWorkUnit.pure_uuid, CitedWorkUnit.unit.label("uv")]
    groups = [CitedWorkUnit.pure_uuid, CitedWorkUnit.unit]
    stmt = select(*cols).where(
        CitedWorkUnit.institution_id == institution.id,
        CitedWorkUnit.level == filters.level,
    )
    if with_author:
        cols.append(Author.pure_uuid.label("av"))
        groups.append(Author.pure_uuid)
        _, author_cond = author_joins(institution)
        stmt = (
            stmt.add_columns(Author.pure_uuid.label("av"))
            .join(
                AuthorWork,
                and_(
                    AuthorWork.institution_id == CitedWorkUnit.institution_id,
                    AuthorWork.work_pure_uuid == CitedWorkUnit.pure_uuid,
                ),
            )
            .join(Author, author_cond)
        )
    return stmt.group_by(*groups).subquery()


def _rollup_value_expr(dim: str) -> Any:
    r = CitedReferenceRollup
    if dim == "pub":
        return func.coalesce(r.top_publisher_id, "none")
    if dim == "imprint":
        return func.coalesce(r.host_org_id, "none")
    if dim == "stype":
        return func.coalesce(r.source_type, "none")
    if dim == "wtype":
        return func.coalesce(r.work_type, "none")
    if dim == "oa":
        return oa_case_expr(r.oa_status)
    if dim == "lic":
        return lic_value_expr(r.best_oa_license)
    if dim == "field":
        return func.coalesce(r.field, "none")
    if dim == "deal":
        return case((r.deal_id.is_not(None), "yes"), else_="no")
    if dim == "read":
        return case((r.read_deal_id.is_not(None), "yes"), else_="no")
    if dim == "lang":
        return func.coalesce(r.language, "none")
    if dim == "ctype":
        return func.coalesce(work_type_normalized(r.citing_work_type), "none")
    raise ValueError(f"unknown rollup facet dimension: {dim}")


def _rollup_label_expr(dim: str, value: Any) -> Any:
    r = CitedReferenceRollup
    op = OpenalexPublisher
    if dim == "pub":
        return case(
            (value == NO_PUBLISHER_ID, "No publisher"),
            else_=func.coalesce(op.display_name, r.top_publisher_name, "Unknown publisher"),
        )
    if dim == "imprint":
        return case(
            (r.top_publisher_id == NO_PUBLISHER_ID, func.coalesce(r.host_org_name, value)),
            else_=func.coalesce(op.display_name, r.host_org_name, "Unknown imprint"),
        )
    return value


def _rollup_facet_stmt(institution: Any, filters: Any, dim: str) -> Any:
    """Rollup-backed facet query summing `ref_count`."""
    r = CitedReferenceRollup
    conds = rollup_conditions(institution, filters, drop=dim)
    value = func.coalesce(_rollup_value_expr(dim), "none")
    label = _rollup_label_expr(dim, value)
    q = select(
        value.label("value"),
        label.label("label"),
        func.sum(r.ref_count).label("count"),
    ).select_from(r)
    if dim == "pub":
        q = q.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == r.top_publisher_id)
    elif dim == "imprint":
        q = q.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == r.host_org_id)
    return q.where(*conds).group_by(value, label).order_by(desc("count"), "value").limit(FACET_CAP)


def facet_select(
    institution: Any,
    filters: Any,
    dim: str,
    unit: str = "references",
) -> Any:
    """The GROUP BY statement behind one facet: filtered facts with the
    dimension's own filter dropped, counts in the selected unit.

    `references` counts rows directly (the facts are unique and no
    author join multiplies them). Every other unit counts a distinct
    target in two levels: group by (value, target) first, then count the
    groups, because a direct count(DISTINCT ...) sorts the whole scan.
    The units dimension reads (work, unit) pairs instead of joining the
    author tables per fact row."""
    fact = CitedReferenceFact
    if dim == "units":
        return _units_facet_stmt(institution, filters, unit)
    if dim in _ROLLUP_DIMS and can_use_rollup(filters, unit, drop=dim):
        return _rollup_facet_stmt(institution, filters, dim)
    cw_name: Any = None
    cw_sq: Any = None
    jn_sq: Any = None
    jn_title = None
    conds = list(conditions(institution, filters, drop=dim))
    if dim in ("imprint", "src"):
        cw_sq = _cw_name_sq()
        cw_name = cw_sq.c.source_name
    if dim == "src":
        jn_sq = _journal_title_sq(conds)
        jn_title = jn_sq.c.title
    value = func.coalesce(_value_expr(dim), "none")
    label = _label_expr(dim, value, cw_name, jn_title)
    q = select(value.label("value"), label.label("label")).select_from(fact)
    if dim == "pub":
        q = q.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == fact.top_publisher_id)
    if dim == "imprint":
        q = q.outerjoin(OpenalexPublisher, OpenalexPublisher.openalex_id == fact.host_org_id)
        q = q.outerjoin(cw_sq, cw_sq.c.w_id == fact.cited_w_id)
    if dim == "src":
        q = q.outerjoin(jn_sq, jn_sq.c.openalex_id == fact.source_id)
        q = q.outerjoin(cw_sq, cw_sq.c.w_id == fact.cited_w_id)
    target = _facet_target(unit)
    if target is None:
        return (
            q.add_columns(func.count().label("count"))
            .where(*conds)
            .group_by(value, label)
            .order_by(desc("count"), "value")
            .limit(FACET_CAP)
        )
    if unit == "authors":
        # Group (value, label, pure_uuid) before joining authors so the
        # author join runs once per (value, work) instead of per fact row.
        wp_sq = (
            q.add_columns(fact.pure_uuid.label("pure_uuid"))
            .where(*conds)
            .group_by(value, label, fact.pure_uuid)
            .offset(0)
            .subquery()
        )
        _, author_cond = author_joins(institution)
        au_sq = (
            select(AuthorWork.work_pure_uuid, Author.pure_uuid.label("target"))
            .join(Author, author_cond)
            .where(AuthorWork.institution_id == institution.id)
            .group_by(AuthorWork.work_pure_uuid, Author.pure_uuid)
            .subquery()
        )
        sq = (
            select(wp_sq.c.value, wp_sq.c.label, au_sq.c.target)
            .select_from(wp_sq)
            .join(au_sq, au_sq.c.work_pure_uuid == wp_sq.c.pure_uuid)
            .group_by(wp_sq.c.value, wp_sq.c.label, au_sq.c.target)
            .subquery()
        )
    else:
        two = q.add_columns(target.label("target")).where(*conds)
        sq = two.group_by(value, label, target).subquery()
    return (
        select(sq.c.value, sq.c.label, func.count().label("count"))
        .group_by(sq.c.value, sq.c.label)
        .order_by(desc("count"), "value")
        .limit(FACET_CAP)
    )


def _units_facet_stmt(institution: Any, filters: Any, unit: str) -> Any:
    """The units facet: distinct (citing work, unit) pairs of
    cited_work_units joined to the filtered facts. A work with no row at
    the level joins on nothing and lands in the "none" bucket, which
    counts works (references: their facts) without a unit there. `references`
    counts rows (a fact meets each unit of its work once); other units
    count their distinct target over (unit, target) groups. The authors
    unit keeps the inner pair join: its target is the author behind each
    (work, unit) pair."""
    fact = CitedReferenceFact
    # The units facet drops its own filter, so the (work, unit) pairs
    # must not carry the units restriction either. The authors unit needs
    # the author behind each pair as its count target.
    by_author = unit == "authors"
    wf = _units_pairs_sq(institution, replace(filters, units=None), with_author=by_author)
    conds = conditions(institution, filters, drop="units")
    uval = func.coalesce(wf.c.uv, "none")
    if by_author:
        sq = (
            select(uval.label("value"), wf.c.av.label("target"))
            .select_from(fact)
            .join(wf, wf.c.pure_uuid == fact.pure_uuid)
            .where(*conds)
            .group_by(uval, wf.c.av)
            .subquery()
        )
        return (
            select(sq.c.value, sq.c.value.label("label"), func.count().label("count"))
            .group_by(sq.c.value)
            .order_by(desc("count"), "value")
            .limit(FACET_CAP)
        )
    target = _facet_target(unit)
    if target is None:
        return (
            select(uval.label("value"), uval.label("label"), func.count().label("count"))
            .select_from(fact)
            .outerjoin(wf, wf.c.pure_uuid == fact.pure_uuid)
            .where(*conds)
            .group_by(uval)
            .order_by(desc("count"), "value")
            .limit(FACET_CAP)
        )
    sq = (
        select(uval.label("value"), target.label("target"))
        .select_from(fact)
        .outerjoin(wf, wf.c.pure_uuid == fact.pure_uuid)
        .where(*conds)
        .group_by(uval, target)
        .subquery()
    )
    return (
        select(sq.c.value, sq.c.value.label("label"), func.count().label("count"))
        .group_by(sq.c.value)
        .order_by(desc("count"), "value")
        .limit(FACET_CAP)
    )


async def facet_counts(
    session: AsyncSession,
    institution: Any,
    filters: Any,
    dim: str,
    unit: str = "references",
) -> list[FacetCount]:
    """The facet rows of one dimension. Two values may resolve to one
    display name (aliasing in the lineage cache); the lower-count entry
    then drops out, so no duplicate labels appear."""
    rows = (await session.execute(facet_select(institution, filters, dim, unit))).all()
    out: list[FacetCount] = []
    seen: set[str] = set()
    for r in rows:
        label = str(r.label)
        if label in seen:
            continue
        seen.add(label)
        out.append(FacetCount(value=r.value, label=label, count=int(r.count)))
    return out
