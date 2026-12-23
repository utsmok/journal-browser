"""Cited-works filters: the frozen filter object, range parsing, and the
SQL predicate builders every cited endpoint aggregates over.

All numbers come from `cited_reference_facts` rows that pass the
filters. Multi-value filters OR within the parameter and AND across
parameters; a facet (or a per-1000 denominator) rebuilds the predicate
with `drop=<dimension>` to leave its own filter out. `none` inside
`pub`, `imprint`, `src` and `lic` selects rows where the column is null.
"""

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import and_, case, distinct, func, or_, select

from ...config import get_settings
from ...models import Author, AuthorWork, CitedReferenceFact, CitedReferenceRollup, CitedWorkUnit
from ...queries import work_type_normalized

#: OA groups every split names; "unknown" covers a null oa_status.
OA_GROUPS = ("gold", "hybrid", "diamond", "bronze", "green", "closed", "unknown")

#: OA groups the `need` parameter accepts.
NEED_GROUPS = ("closed", "bronze", "green")

#: Facet dimensions; each leaves its own filter out.
FACET_DIMS = (
    "pub",
    "imprint",
    "src",
    "stype",
    "wtype",
    "oa",
    "lic",
    "field",
    "deal",
    "read",
    "lang",
    "ctype",
    "units",
)

UNITS = ("references", "cited", "citing", "authors")

Range = tuple[int, int]

_YEAR_RANGE = re.compile(r"^(?:(\d{4})?-(\d{4})?|(\d{4}))$")
_INT_RANGE = re.compile(r"^(?:(-?\d+)?-(-?\d+)?|(-?\d+))$")


def parse_year_range(raw: str | None) -> Range | None:
    """`2020-2026`, `2020-`, `-2024` or a single year, else None."""
    return _parse_range(raw, _YEAR_RANGE)


def parse_int_range(raw: str | None) -> Range | None:
    """`0-10`, `5-`, `-3` or a single value (ages may be negative)."""
    return _parse_range(raw, _INT_RANGE)


def last_complete_citing_year() -> int:
    """The last complete citing year: the previous calendar year, or the
    `cited_complete_through_year` setting when it is lower. The current
    calendar year is never complete, so a setting above the previous year
    is ignored."""
    previous = date.today().year - 1
    pinned = get_settings().cited_complete_through_year
    if pinned is not None and pinned < previous:
        return pinned
    return previous


def resolve_citing_years(parsed: Range | None, *, partial: bool) -> Range:
    """The citing-year range one request counts, from the `cy` parameter.

    Without `partial` every range ends at `last_complete_citing_year()`:
    the default starts at `cited_works_from_year`, an explicit range is
    cut at the last complete year (open ends included, which
    `_parse_range` hands back as a large bound), and a range that starts
    above the last complete year inverts, which selects nothing. With
    `partial` the range is used as given, and the default runs up to the
    current calendar year. `partial` itself never reaches `CitedFilters`;
    only the resolved range does, so two requests with the same resolved
    range share one cache entry."""
    if parsed is None:
        if partial:
            return (get_settings().cited_works_from_year, date.today().year)
        return (get_settings().cited_works_from_year, last_complete_citing_year())
    lo, hi = parsed
    if partial:
        return (lo, hi)
    return (lo, min(hi, last_complete_citing_year()))


def _parse_range(raw: str | None, pattern: re.Pattern[str]) -> Range | None:
    if raw is None:
        return None
    m = pattern.match(raw.strip())
    if not m:
        raise ValueError(f"invalid range: {raw!r}")
    lo_s, hi_s, single = m.groups()
    if single:
        return (int(single), int(single))
    lo = int(lo_s) if lo_s else None
    hi = int(hi_s) if hi_s else None
    if lo is None:
        return None if hi is None else (-(10**6), hi)
    if hi is None:
        return (lo, 10**6)
    if lo > hi:
        raise ValueError(f"range start after end: {raw!r}")
    return (lo, hi)


def id_values(raw: list[str] | None) -> tuple[str | None, ...] | None:
    """Multi-value ids where the literal `none` means "the column is
    null"; carried as a tuple so the filter stays hashable for keys."""
    if not raw:
        return None
    return tuple(None if v == "none" else v for v in raw)


def str_values(raw: list[str] | None) -> tuple[str, ...] | None:
    return tuple(raw) if raw else None


@dataclass(frozen=True, slots=True)
class CitedFilters:
    """Every cited-works filter in one object; tuples keep it hashable so
    it can ride in cache keys directly."""

    year_range: Range
    level: str = "faculty"
    units: tuple[str, ...] | None = None
    kinds: tuple[str, ...] | None = None
    ctypes: tuple[str, ...] | None = None
    pubs: tuple[str | None, ...] | None = None
    imprints: tuple[str | None, ...] | None = None
    sources: tuple[str | None, ...] | None = None
    stypes: tuple[str, ...] | None = None
    wtypes: tuple[str, ...] | None = None
    pub_years: Range | None = None
    ages: Range | None = None
    oa: tuple[str, ...] | None = None
    lics: tuple[str | None, ...] | None = None
    fields: tuple[str, ...] | None = None
    deal: str | None = None
    read: str | None = None
    langs: tuple[str, ...] | None = None
    clean: bool = True
    own: str = "include"
    need: tuple[str, ...] = ("closed",)
    #: Works endpoints only: drop cited works whose metadata was never
    #: fetched (queue status other than "ok"). Applied where the works
    #: statements join cited_works, not in conditions().
    fetched: bool = False


def _null_or(values: tuple[str | None, ...] | None, column: Any) -> Any | None:
    """OR within one multi-value filter; a None entry selects nulls."""
    if values is None:
        return None
    ids = [v for v in values if v is not None]
    parts = [column.in_(ids)] if ids else []
    if None in values:
        parts.append(column.is_(None))
    return or_(*parts) if parts else None


def _oa_condition(column: Any, values: tuple[str, ...] | None) -> Any | None:
    """OA group values; `unknown` matches the null status."""
    if not values:
        return None
    groups = [v for v in values if v != "unknown"]
    parts = [column.in_(groups)] if groups else []
    if "unknown" in values:
        parts.append(column.is_(None))
    return or_(*parts) if parts else None


def _kind_condition(column: Any, values: tuple[str, ...] | None) -> Any | None:
    """Kind filter; `unknown` also matches rows not yet stamped (NULL),
    which read as unknown."""
    if not values:
        return None
    named = [v for v in values if v != "unknown"]
    parts = [column.in_(named)] if named else []
    if "unknown" in values:
        parts.append(column.is_(None))
    return or_(*parts) if parts else None


def qualifying_works(institution: Any, filters: CitedFilters) -> Any:
    """The citing works behind the units filter: the works with a
    cited_work_units row at the filter's level and unit (work-level
    affiliations, profile fallback included). `conditions()` filters
    facts with `pure_uuid IN (this)`, which keeps author-less references
    out and needs no author join in the aggregating statement."""
    return select(CitedWorkUnit.pure_uuid).where(
        CitedWorkUnit.institution_id == institution.id,
        CitedWorkUnit.level == filters.level,
        CitedWorkUnit.unit.in_(list(filters.units or ())),
    )


def author_joins(institution: Any) -> list[Any]:
    """author_works + authors join conditions for one institution; the
    author gate follows the institution's require_confirmed_affiliation,
    as unit_work_conditions does for works queries."""
    return [
        and_(
            AuthorWork.institution_id == CitedReferenceFact.institution_id,
            AuthorWork.work_pure_uuid == CitedReferenceFact.pure_uuid,
        ),
        and_(
            Author.institution_id == AuthorWork.institution_id,
            Author.pure_uuid == AuthorWork.author_pure_uuid,
            *([Author.confirmed.is_(True)] if institution.require_confirmed_affiliation else []),
        ),
    ]


def conditions(institution: Any, filters: CitedFilters, *, drop: str | None = None) -> list[Any]:
    """The WHERE list for `cited_reference_facts` rows of one
    institution; any facet dimension can be dropped by name."""
    lo, hi = filters.year_range
    conds: list[Any] = [
        CitedReferenceFact.institution_id == institution.id,
        CitedReferenceFact.citing_year >= lo,
        CitedReferenceFact.citing_year <= hi,
    ]
    if filters.clean:
        conds += [
            CitedReferenceFact.is_retracted.is_(False),
            CitedReferenceFact.is_paratext.is_(False),
        ]
    if filters.own == "exclude":
        conds.append(CitedReferenceFact.cited_is_own.is_(False))
    if filters.units and drop != "units":
        conds.append(
            CitedReferenceFact.pure_uuid.in_(qualifying_works(institution, filters)),
        )
    if filters.kinds and drop != "kind":
        cond = _kind_condition(CitedReferenceFact.kind, filters.kinds)
        if cond is not None:
            conds.append(cond)
    if filters.ctypes and drop != "ctype":
        conds.append(
            work_type_normalized(CitedReferenceFact.citing_work_type).in_(list(filters.ctypes))
        )
    for values, column, name in (
        (filters.pubs, CitedReferenceFact.top_publisher_id, "pub"),
        (filters.imprints, CitedReferenceFact.host_org_id, "imprint"),
        (filters.sources, CitedReferenceFact.source_id, "src"),
    ):
        if values and drop != name:
            cond = _null_or(values, column)
            if cond is not None:
                conds.append(cond)
    if filters.stypes and drop != "stype":
        conds.append(CitedReferenceFact.source_type.in_(list(filters.stypes)))
    if filters.wtypes and drop != "wtype":
        conds.append(CitedReferenceFact.work_type.in_(list(filters.wtypes)))
    if filters.pub_years and drop != "py":
        py_lo, py_hi = filters.pub_years
        conds += [
            CitedReferenceFact.publication_year >= py_lo,
            CitedReferenceFact.publication_year <= py_hi,
        ]
    if filters.ages and drop != "age":
        age_lo, age_hi = filters.ages
        conds += [
            CitedReferenceFact.age_years >= age_lo,
            CitedReferenceFact.age_years <= age_hi,
        ]
    if filters.oa and drop != "oa":
        cond = _oa_condition(CitedReferenceFact.oa_status, filters.oa)
        if cond is not None:
            conds.append(cond)
    if filters.lics and drop != "lic":
        cond = _null_or(filters.lics, CitedReferenceFact.best_oa_license)
        if cond is not None:
            conds.append(cond)
    if filters.fields and drop != "field":
        conds.append(CitedReferenceFact.field.in_(list(filters.fields)))
    if filters.deal and drop != "deal":
        if filters.deal == "yes":
            conds.append(CitedReferenceFact.deal_id.is_not(None))
        else:
            conds.append(CitedReferenceFact.deal_id.is_(None))
    if filters.read and drop != "read":
        if filters.read == "yes":
            conds.append(CitedReferenceFact.read_deal_id.is_not(None))
        else:
            conds.append(CitedReferenceFact.read_deal_id.is_(None))
    if filters.langs and drop != "lang":
        conds.append(CitedReferenceFact.language.in_(list(filters.langs)))
    return conds


def need_condition(filters: CitedFilters) -> Any:
    """Rows counted as needing access: oa_status in the `need` set."""
    return _oa_condition(CitedReferenceFact.oa_status, filters.need)


def uncovered_need_condition(filters: CitedFilters) -> Any:
    """Rows needing access with no current read deal: the uncovered gap."""
    return and_(need_condition(filters), CitedReferenceFact.read_deal_id.is_(None))


def covered_need_condition(filters: CitedFilters) -> Any:
    """Rows needing access that a current read deal covers."""
    return and_(need_condition(filters), CitedReferenceFact.read_deal_id.is_not(None))


def _open_groups(filters: CitedFilters) -> tuple[str, ...]:
    """The OA groups that do not need access: every group outside the
    `need` switch and outside `unknown` (unknown status says nothing)."""
    return tuple(g for g in OA_GROUPS if g not in filters.need and g != "unknown")


def open_oa_condition(filters: CitedFilters) -> Any:
    """Rows whose OA status is an open group under the `need` switch."""
    return _oa_condition(CitedReferenceFact.oa_status, _open_groups(filters))


def can_use_rollup(filters: CitedFilters, unit: str, *, drop: str | None = None) -> bool:
    """True when the query can aggregate over `cited_reference_rollup`
    (sum(ref_count)) instead of scanning `cited_reference_facts`."""
    if unit != "references":
        return False
    if filters.units and drop != "units":
        return False
    if filters.sources and drop != "src":
        return False
    if filters.pub_years and drop != "py":
        return False
    return not (filters.ages and drop != "age")


def rollup_conditions(
    institution: Any, filters: CitedFilters, *, drop: str | None = None
) -> list[Any]:
    """The WHERE list for `cited_reference_rollup` rows of one institution."""
    lo, hi = filters.year_range
    conds: list[Any] = [
        CitedReferenceRollup.institution_id == institution.id,
        CitedReferenceRollup.citing_year >= lo,
        CitedReferenceRollup.citing_year <= hi,
    ]
    if filters.clean:
        conds += [
            CitedReferenceRollup.is_retracted.is_(False),
            CitedReferenceRollup.is_paratext.is_(False),
        ]
    if filters.own == "exclude":
        conds.append(CitedReferenceRollup.cited_is_own.is_(False))
    if filters.units and drop != "units":
        # The rollup has no work id; a units filter can never ride the
        # rollup (can_use_rollup refuses), so this only documents the
        # drop contract.
        raise ValueError("units filter on the rollup path")
    if filters.kinds and drop != "kind":
        cond = _kind_condition(CitedReferenceRollup.kind, filters.kinds)
        if cond is not None:
            conds.append(cond)
    if filters.ctypes and drop != "ctype":
        conds.append(
            work_type_normalized(CitedReferenceRollup.citing_work_type).in_(list(filters.ctypes))
        )
    for values, column, name in (
        (filters.pubs, CitedReferenceRollup.top_publisher_id, "pub"),
        (filters.imprints, CitedReferenceRollup.host_org_id, "imprint"),
    ):
        if values and drop != name:
            cond = _null_or(values, column)
            if cond is not None:
                conds.append(cond)
    if filters.stypes and drop != "stype":
        conds.append(CitedReferenceRollup.source_type.in_(list(filters.stypes)))
    if filters.wtypes and drop != "wtype":
        conds.append(CitedReferenceRollup.work_type.in_(list(filters.wtypes)))
    if filters.oa and drop != "oa":
        cond = _oa_condition(CitedReferenceRollup.oa_status, filters.oa)
        if cond is not None:
            conds.append(cond)
    if filters.lics and drop != "lic":
        cond = _null_or(filters.lics, CitedReferenceRollup.best_oa_license)
        if cond is not None:
            conds.append(cond)
    if filters.fields and drop != "field":
        conds.append(CitedReferenceRollup.field.in_(list(filters.fields)))
    if filters.deal and drop != "deal":
        if filters.deal == "yes":
            conds.append(CitedReferenceRollup.deal_id.is_not(None))
        else:
            conds.append(CitedReferenceRollup.deal_id.is_(None))
    if filters.read and drop != "read":
        if filters.read == "yes":
            conds.append(CitedReferenceRollup.read_deal_id.is_not(None))
        else:
            conds.append(CitedReferenceRollup.read_deal_id.is_(None))
    if filters.langs and drop != "lang":
        conds.append(CitedReferenceRollup.language.in_(list(filters.langs)))
    return conds


def rollup_need_condition(filters: CitedFilters) -> Any:
    """Rollup rows counted as needing access: oa_status in the `need` set."""
    return _oa_condition(CitedReferenceRollup.oa_status, filters.need)


def rollup_uncovered_need_condition(filters: CitedFilters) -> Any:
    """Rollup rows needing access with no current read deal: the gap."""
    return and_(rollup_need_condition(filters), CitedReferenceRollup.read_deal_id.is_(None))


def rollup_covered_need_condition(filters: CitedFilters) -> Any:
    """Rollup rows needing access that a current read deal covers."""
    return and_(rollup_need_condition(filters), CitedReferenceRollup.read_deal_id.is_not(None))


def rollup_open_oa_condition(filters: CitedFilters) -> Any:
    """Rollup rows whose OA status is an open group under the `need` switch."""
    return _oa_condition(CitedReferenceRollup.oa_status, _open_groups(filters))


def rollup_count(cond: Any | None = None) -> Any:
    """Sum of `ref_count` over `cited_reference_rollup`, optionally filtered."""
    total = func.sum(CitedReferenceRollup.ref_count)
    return func.coalesce(total.filter(cond), 0) if cond is not None else func.coalesce(total, 0)


def rollup_oa_split_counts() -> list[Any]:
    """One FILTER sum(ref_count) per OA group, in OA_GROUPS order."""
    return [
        rollup_count(_oa_condition(CitedReferenceRollup.oa_status, (group,))) for group in OA_GROUPS
    ]


def unit_key(unit: str) -> Any:
    """The column that tells two units of `cited` or `citing` apart on a
    fact row: the cited work behind its resolved id (a merged work keeps
    that id), or the citing work."""
    if unit == "cited":
        return func.coalesce(CitedReferenceFact.resolved_w_id, CitedReferenceFact.cited_w_id)
    return CitedReferenceFact.pure_uuid


def unit_count(unit: str, cond: Any | None = None, *, author_joined: bool = False) -> Any:
    """Aggregate counting the selected unit, optionally restricted with a
    FILTER condition. The author join no longer multiplies rows (the
    units filter rides in conditions() as an IN on qualifying works), so
    `references` is a plain count; `author_joined` stays in the signature
    for the authors unit's call sites."""
    if unit == "references":
        base = func.count()
    elif unit in ("cited", "citing"):
        base = func.count(distinct(unit_key(unit)))
    elif unit == "authors":
        if not author_joined:
            raise ValueError("unit=authors requires the author join")
        base = func.count(distinct(Author.pure_uuid))
    else:
        raise ValueError(f"unknown unit: {unit}")
    return base.filter(cond) if cond is not None else base


def oa_conditions() -> list[Any]:
    """One OA group condition per group, in OA_GROUPS order."""
    return [_oa_condition(CitedReferenceFact.oa_status, (group,)) for group in OA_GROUPS]


def oa_split_counts(unit: str, *, author_joined: bool = False) -> list[Any]:
    """One FILTER count per OA group, in OA_GROUPS order."""
    return [unit_count(unit, cond, author_joined=author_joined) for cond in oa_conditions()]


def oa_case_expr(column: Any) -> Any:
    """A row's OA group with nulls named: the facet value vocabulary."""
    return func.coalesce(column, "unknown")


def lic_value_expr(column: Any) -> Any:
    """A row's license with nulls named `none`: the lic facet value."""
    return func.coalesce(column, "none")


def deal_value_expr() -> Any:
    """The deal facet value: yes/no, never null."""
    return case(
        (CitedReferenceFact.deal_id.is_not(None), "yes"),
        else_="no",
    )


def read_value_expr() -> Any:
    """The read facet value: current read access yes/no, never null."""
    return case(
        (CitedReferenceFact.read_deal_id.is_not(None), "yes"),
        else_="no",
    )
