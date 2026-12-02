"""Cited-works facet counts: one aggregate per dimension, each leaving
its own filter out, capped at FACET_CAP entries, most counted first."""

from typing import Any

from sqlalchemy import case, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import (
    NO_PUBLISHER_ID,
    Author,
    AuthorWork,
    CitedReferenceFact,
    CitedWork,
    Journal,
    OpenalexPublisher,
)
from ...queries import work_type_normalized
from ...schemas import FacetCount
from ...services.works_query import unit_key
from .filters import (
    author_joins,
    conditions,
    deal_value_expr,
    lic_value_expr,
    needs_author_join,
    oa_case_expr,
    unit_count,
)

#: Facet entries per dimension.
FACET_CAP = 200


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
    if dim == "lang":
        return func.coalesce(fact.language, "none")
    if dim == "ctype":
        return func.coalesce(work_type_normalized(fact.citing_work_type), "none")
    raise ValueError(f"unknown facet dimension: {dim}")


def _label_expr(dim: str, value: Any) -> Any:
    """Display name of a facet value; publisher and imprint names come
    from the lineage cache when the facts copy is null, journal names
    from the journals table. The no-publisher bundle and the null-id
    unknown row get their fixed labels."""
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
                func.coalesce(CitedWork.source_name, fact.host_org_name, value),
            ),
            else_=func.coalesce(op.display_name, fact.host_org_name, "Unknown imprint"),
        )
    if dim == "src":
        return func.coalesce(Journal.title, CitedWork.source_name, value)
    return value


def facet_select(
    institution: Any,
    filters: Any,
    dim: str,
    unit: str = "references",
) -> Any:
    """The GROUP BY statement behind one facet: filtered facts with the
    dimension's own filter dropped, counts in the selected unit."""
    join_authors = needs_author_join(filters, drop=dim) or dim == "units" or unit == "authors"
    raw_value = unit_key(filters.level) if dim == "units" else _value_expr(dim)
    value = func.coalesce(raw_value, "none")
    label = _label_expr(dim, value)
    q = select(
        value.label("value"),
        label.label("label"),
        unit_count(unit, author_joined=join_authors).label("count"),
    ).select_from(CitedReferenceFact)
    if dim == "pub":
        q = q.outerjoin(
            OpenalexPublisher, OpenalexPublisher.openalex_id == CitedReferenceFact.top_publisher_id
        )
    if dim == "imprint":
        # The imprint's own value decides the label, not the top
        # publisher; the source name for the no-publisher bundle comes
        # from cited_works (a 1:1 join, so no row multiplication).
        q = q.outerjoin(
            OpenalexPublisher, OpenalexPublisher.openalex_id == CitedReferenceFact.host_org_id
        )
        q = q.outerjoin(CitedWork, CitedWork.w_id == CitedReferenceFact.cited_w_id)
    if dim == "src":
        q = q.outerjoin(Journal, Journal.openalex_id == CitedReferenceFact.source_id)
        q = q.outerjoin(CitedWork, CitedWork.w_id == CitedReferenceFact.cited_w_id)
    if join_authors:
        aw_cond, author_cond = author_joins(institution)
        q = q.join(AuthorWork, aw_cond).join(Author, author_cond)
    return (
        q.where(*conditions(institution, filters, drop=dim))
        .group_by(value, label)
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
