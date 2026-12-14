"""Per-year collaboration snapshot behind default-filters requests with a
custom publication-year range.

Slicing a year range out of the default filters used to re-run the whole
partner rollup on every request (2.7 s cold on ut for the list, 0.3 s for
the map). The snapshot below is built once per harvest epoch over the full
institution window; every stored aggregate is additive across years (a work
has exactly one year), so summing the stored per-year rows over a range
reproduces the direct SQL aggregates exactly.
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, case, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import Institution, Journal, PartnerInstitution, Work
from ...queries import cache_epoch
from ...schemas import CollaborationTrendYear
from ..cache import SNAPSHOT_CACHE, SNAPSHOT_TTL, cache_build
from ..collaborations_detail import OA_OPEN_STATUSES
from ..concurrency import together
from ..works_query import unit_key, unit_work_conditions
from .facets import _overview_trend
from .filters import (
    CollaborationFilters,
    _credits,
    _home_country,
    _primary_topic,
    _selected,
    _work_conditions,
)


@dataclass(slots=True)
class YearlyCollabSnapshot:
    """Everything the default collaborations list and map need for any
    publication-year range, grouped per year so a range is a slice."""

    #: ror -> (name, org_type, country_code, city, lat, lng, parent_ror,
    #: parent_name, in_ror); partner attributes never vary by year.
    partners_meta: dict[str, tuple]
    #: (ror, year, works, corresponding_works, home_corresponding_works,
    #: authorships, oa_works, closed_works, sources) per (ror, year).
    partner_years: list[tuple]
    #: Exact full-window output of _overview_trend.
    trend: list[CollaborationTrendYear]
    #: Sorted years with at least one institution work.
    work_years: list[int]
    #: year -> raw link payload -> distinct works.
    by_source_years: dict[int, dict[str, int]]
    #: dim -> year -> [(value, works)] for the simple facets.
    facets_years: dict[str, dict[int, list[tuple[str, int]]]]
    #: dim -> (year, key, openalex-name max, any-name max, code max,
    #: acronym max, works, payloads) per (year, key). The two name columns
    #: stay separate because _credit_name prefers the OpenAlex name whenever
    #: one exists, which max-then-coalesce across years would lose.
    credit_years: dict[str, list[tuple]]


def _is_default_collab_filters(filters: CollaborationFilters) -> bool:
    """True when every filter except year_range is at its default, so the
    request can be served from the per-year snapshot."""
    return (
        not (filters.q or "").strip()
        and not filters.org_types
        and not filters.countries
        and filters.level == "faculty"
        and not filters.faculty
        and not filters.funders
        and not filters.projects
        and not filters.sources
        and not filters.oa_statuses
        and not filters.topics
        and filters.size == "standard"
        and filters.rollup
        and filters.lead == "all"
        and filters.min_works in (None, 1)
        and filters.shares_deals is None
    )


async def _yearly_collab_snapshot(
    session: AsyncSession,
    institution: Institution,
    deal_rors: frozenset[str],
    jisc_map: dict[str, int],
) -> YearlyCollabSnapshot:
    """The snapshot for `institution`, built once per harvest epoch under
    the cache's single-flight lock. `deal_rors` and `jisc_map` ride along
    for call-site symmetry; the default filters never consult them, so the
    snapshot does not depend on their values."""
    epoch = await cache_epoch(session)
    return await cache_build(
        SNAPSHOT_CACHE,
        ("collab_yearly_v1", institution.id, epoch),
        SNAPSHOT_TTL,
        lambda: _build_yearly_collab(session, institution),
    )


def _grouped_by_year(rows: Any) -> dict[int, list[tuple]]:
    """(year, value, count) rows as year -> [(value, count)]."""
    out: dict[int, list[tuple]] = {}
    for year, value, count in rows:
        out.setdefault(int(year), []).append((str(value), int(count)))
    return out


async def _credit_year_rows(
    own: AsyncSession,
    institution: Institution,
    selected: Any,
    dimension: str,
) -> list[tuple]:
    """_credit_facet's aggregate grouped by (year, key), with the two name
    maxima of _credit_name kept apart."""
    credits = _credits(institution, dimension)
    rows = await own.execute(
        select(
            Work.year,
            credits.c.key,
            func.max(case((credits.c.payload == "openalex", credits.c.name))),
            func.max(credits.c.name),
            func.max(credits.c.code),
            func.max(credits.c.acronym),
            func.count(func.distinct(credits.c.work)),
            func.array_agg(distinct(credits.c.payload)),
        )
        .join(Work, and_(Work.institution_id == institution.id, Work.pure_uuid == credits.c.work))
        .where(credits.c.work.in_(select(selected.c.work)), credits.c.key.is_not(None))
        .group_by(Work.year, credits.c.key)
    )
    return [tuple(row) for row in rows]


async def _build_yearly_collab(
    session: AsyncSession,
    institution: Institution,
) -> YearlyCollabSnapshot:
    default_filters = CollaborationFilters()
    selected = _selected(institution, default_filters)
    home_cc = await _home_country(session, institution)

    async def q_meta(own: AsyncSession) -> dict[str, tuple]:
        rows = await own.execute(
            select(
                PartnerInstitution.ror,
                PartnerInstitution.name,
                PartnerInstitution.org_type,
                PartnerInstitution.country_code,
                PartnerInstitution.city,
                PartnerInstitution.lat,
                PartnerInstitution.lng,
                PartnerInstitution.parent_ror,
                PartnerInstitution.parent_name,
                PartnerInstitution.payload.is_not(None).label("in_ror"),
            ).where(PartnerInstitution.ror.in_(select(selected.c.ror)))
        )
        return {
            row.ror: (
                row.name,
                row.org_type,
                row.country_code,
                row.city,
                row.lat,
                row.lng,
                row.parent_ror,
                row.parent_name,
                bool(row.in_ror),
            )
            for row in rows
        }

    async def q_partner_years(own: AsyncSession) -> list[tuple]:
        rows = await own.execute(
            select(
                selected.c.ror,
                selected.c.year,
                func.count(),
                func.count().filter(selected.c.corresponding),
                func.count().filter(selected.c.home_corresponding),
                func.sum(selected.c.authorships),
                func.count().filter(selected.c.oa_status.in_(OA_OPEN_STATUSES)),
                func.count().filter(selected.c.oa_status == "closed"),
                func.array_agg(distinct(selected.c.source)),
            ).group_by(selected.c.ror, selected.c.year)
        )
        return [
            (
                str(row[0]),
                int(row[1]),
                int(row[2]),
                int(row[3]),
                int(row[4]),
                int(row[5] or 0),
                int(row[6]),
                int(row[7] or 0),
                tuple(row[8] or ()),
            )
            for row in rows
        ]

    async def q_trend(own: AsyncSession) -> list[CollaborationTrendYear]:
        trend, *_ = await _overview_trend(own, institution, default_filters, selected, home_cc)
        return trend

    async def q_work_years(own: AsyncSession) -> list[int]:
        rows = await own.execute(
            select(Work.year).where(*_work_conditions(institution, default_filters)).distinct()
        )
        return sorted(int(year) for year in rows.scalars())

    async def q_by_source(own: AsyncSession) -> dict[int, dict[str, int]]:
        rows = await own.execute(
            select(
                selected.c.year, selected.c.source, func.count(func.distinct(selected.c.work))
            ).group_by(selected.c.year, selected.c.source)
        )
        out: dict[int, dict[str, int]] = {}
        for year, source, count in rows:
            out.setdefault(int(year), {})[str(source)] = int(count)
        return out

    async def q_org_type(own: AsyncSession) -> dict[int, list[tuple]]:
        sel = _selected(institution, default_filters, partner="org_type")
        col = func.coalesce(func.lower(PartnerInstitution.org_type), "unknown")
        return _grouped_by_year(
            await own.execute(
                select(sel.c.year, col.label("value"), func.count(func.distinct(sel.c.work)))
                .select_from(sel)
                .join(PartnerInstitution, PartnerInstitution.ror == sel.c.ror)
                .where(col.is_not(None))
                .group_by(sel.c.year, col)
            )
        )

    async def q_country(own: AsyncSession) -> dict[int, list[tuple]]:
        sel = _selected(institution, default_filters, partner="country")
        col = func.upper(PartnerInstitution.country_code)
        return _grouped_by_year(
            await own.execute(
                select(sel.c.year, col.label("value"), func.count(func.distinct(sel.c.work)))
                .select_from(sel)
                .join(PartnerInstitution, PartnerInstitution.ror == sel.c.ror)
                .where(col.is_not(None))
                .group_by(sel.c.year, col)
            )
        )

    async def q_oa_status(own: AsyncSession) -> dict[int, list[tuple]]:
        sel = _selected(institution, default_filters, work="oa_status")
        col = func.lower(sel.c.oa_status)
        return _grouped_by_year(
            await own.execute(
                select(sel.c.year, col.label("value"), func.count(func.distinct(sel.c.work)))
                .where(col.is_not(None))
                .group_by(sel.c.year, col)
            )
        )

    async def q_topic(own: AsyncSession) -> dict[int, list[tuple]]:
        sel = _selected(institution, default_filters, work="topic")
        topic = _primary_topic()
        return _grouped_by_year(
            await own.execute(
                select(sel.c.year, topic.label("value"), func.count(func.distinct(sel.c.work)))
                .select_from(sel)
                .join(Journal, Journal.issn_l == sel.c.journal_issn_l)
                .where(topic.is_not(None), topic != "")
                .group_by(sel.c.year, topic)
            )
        )

    async def q_orgunit(own: AsyncSession) -> dict[int, list[tuple]]:
        sel = _selected(institution, default_filters, work="orgunit")
        key = unit_key(default_filters.level)
        return _grouped_by_year(
            await own.execute(
                select(Work.year, key.label("value"), func.count(func.distinct(Work.pure_uuid)))
                .where(
                    *_work_conditions(institution, default_filters, drop="orgunit"),
                    *unit_work_conditions(institution, default_filters.level),
                    Work.pure_uuid.in_(select(sel.c.work)),
                    key.is_not(None),
                    func.btrim(key) != "",
                )
                .group_by(Work.year, key)
            )
        )

    (
        meta,
        partner_years,
        trend,
        work_years,
        by_source,
        org_type,
        country,
        oa_status,
        topic,
        orgunit,
        funders,
        projects,
    ) = await together(
        session,
        [
            q_meta,
            q_partner_years,
            q_trend,
            q_work_years,
            q_by_source,
            q_org_type,
            q_country,
            q_oa_status,
            q_topic,
            q_orgunit,
            lambda own: _credit_year_rows(own, institution, selected, "funder"),
            lambda own: _credit_year_rows(own, institution, selected, "project"),
        ],
    )
    return YearlyCollabSnapshot(
        partners_meta=meta,
        partner_years=partner_years,
        trend=trend,
        work_years=work_years,
        by_source_years=by_source,
        facets_years={
            "org_type": org_type,
            "country": country,
            "oa_status": oa_status,
            "topic": topic,
            "orgunit": orgunit,
        },
        credit_years={"funder": funders, "project": projects},
    )
