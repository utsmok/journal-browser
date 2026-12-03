"""Cited-works dashboard response schemas (docs/plans/cited-works-dashboard.md).

Every number counts `cited_reference_facts` rows through the selected
unit; shapes follow .audit/cited-works-api-contract.md.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from .common import FacetCount

#: OA groups every split and trend part names; "unknown" covers a null
#: oa_status (not fetched yet, or a 404).
OaGroups = Literal["gold", "hybrid", "diamond", "bronze", "green", "closed", "unknown"]

#: What one row of a cited table counts.
CitedUnit = Literal["references", "cited", "citing", "authors"]


class CitedOaSplit(BaseModel):
    gold: int = 0
    hybrid: int = 0
    diamond: int = 0
    bronze: int = 0
    green: int = 0
    closed: int = 0
    unknown: int = 0


class CitedDealBrief(BaseModel):
    """The current deal behind a row's journals, latest end_year wins."""

    id: int
    name: str | None = None
    end_year: int | None = None


class CitedTrend(BaseModel):
    """Per citing year, in the selected unit."""

    years: list[int] = []
    values: list[float] = []


class CitedCoverage(BaseModel):
    """How much of the citable population the harvest has covered; ignores
    the query filters. `from_year` is the harvest window setting
    (cited_works_from_year), independent of the query filters."""

    from_year: int
    pure_works: int
    matched_works: int
    citing_works_with_refs: int
    refs_pending: int
    refs_failed: int
    cited_total: int
    cited_fetched: int
    backfill_complete: bool
    fetched_at: datetime | None = None


class CitedTotals(BaseModel):
    unit: CitedUnit
    count: int
    cited_works: int
    publishers: int
    needs_access: int
    needs_access_share: float
    needs_access_covered: int = 0
    needs_access_uncovered: int = 0
    needs_access_uncovered_share: float = 0.0
    in_deal: int
    in_deal_share: float
    oa: CitedOaSplit
    citing_authors: int
    citing_works: int = 0


class CitedYearRange(BaseModel):
    min: int | None = None
    max: int | None = None


class CitedFacets(BaseModel):
    """Every filter dimension with its own filter dropped, most counted
    first, capped at 200 entries."""

    pub: list[FacetCount] = []
    imprint: list[FacetCount] = []
    src: list[FacetCount] = []
    stype: list[FacetCount] = []
    wtype: list[FacetCount] = []
    oa: list[FacetCount] = []
    lic: list[FacetCount] = []
    field: list[FacetCount] = []
    deal: list[FacetCount] = []
    lang: list[FacetCount] = []
    ctype: list[FacetCount] = []
    units: list[FacetCount] = []


class CitedSummaryResponse(BaseModel):
    coverage: CitedCoverage
    totals: CitedTotals
    year_range: CitedYearRange
    facets: CitedFacets


class CitedImprint(BaseModel):
    """One host organization under a publisher."""

    id: str | None = None
    name: str | None = None
    references: int
    needs_access: int
    oa: CitedOaSplit


class CitedPublisherRow(BaseModel):
    """One top publisher of the filtered references. The `breadth` sort
    key orders by `citing_authors`, the displayed breadth column; the
    repository bundle sits under publisher_id "no-publisher" (name null,
    labelled by the frontend) and unknown metadata stays id None."""

    publisher_id: str | None = None
    publisher_name: str | None = None
    references: int
    share: float
    citing_works: int
    cited_works: int
    needs_access: int
    needs_access_share: float
    needs_access_uncovered: int = 0
    needs_access_uncovered_share: float = 0.0
    oa: CitedOaSplit
    in_deal: int
    in_deal_share: float
    deal: CitedDealBrief | None = None
    citing_authors: int
    faculties: int
    median_age: float | None = None
    trend: CitedTrend
    growth: float | None = None
    imprints: list[CitedImprint] = []
    imprint_count: int = 0


class CitedPublishersResponse(BaseModel):
    total: int
    rows: list[CitedPublisherRow]


class CitedDrawerJournal(BaseModel):
    """Journal row inside the publisher drawer."""

    source_id: str
    issn_l: str | None = None
    name: str | None = None
    references: int
    needs_access: int
    oa: CitedOaSplit
    deal: CitedDealBrief | None = None


class CitedDrawerImprint(CitedImprint):
    journals: list[CitedDrawerJournal] = []


class CitedTrendParts(BaseModel):
    """Per-year counts, one list per OA group, aligned with `years`."""

    years: list[int]
    parts: dict[OaGroups, list[int]]


class CitedDealRow(BaseModel):
    """A current deal of the institution that covers the drawer's journals."""

    id: int
    name: str | None = None
    consortium: str | None = None
    status: str
    start_year: int | None = None
    end_year: int | None = None
    journals: int


class CitedPublisherDetail(BaseModel):
    publisher_id: str | None = None
    publisher_name: str | None = None
    references: int
    share: float
    oa: CitedOaSplit
    needs_access: int
    needs_access_uncovered: int = 0
    needs_access_uncovered_share: float = 0.0
    in_deal: int
    in_deal_share: float
    trend: CitedTrendParts
    imprints: list[CitedDrawerImprint] = []
    journals: list[CitedDrawerJournal] = []
    age_histogram: list["CitedAgeBucket"] = []
    faculties: list[FacetCount] = []
    deals: list[CitedDealRow] = []


class CitedTrendSeries(BaseModel):
    id: str | None = None
    name: str | None = None
    values: list[float] = []


class CitedOaShare(BaseModel):
    years: list[int]
    parts: dict[OaGroups, list[float]]


class CitedTrendResponse(BaseModel):
    years: list[int]
    series: list[CitedTrendSeries]
    oa_share: CitedOaShare
    #: Every publisher outside `series` (id "other"), when `other` was on.
    other: CitedTrendSeries | None = None
    #: Per-year OA group counts of the `split` publisher.
    split: CitedTrendParts | None = None


class CitedAgeBucket(BaseModel):
    label: str
    max_age: int | None = None
    oa: CitedOaSplit


class CitedAgeStats(BaseModel):
    median: float | None = None
    p25: float | None = None
    p75: float | None = None
    older_share: float
    window_closed_share: float


class CitedHeatmap(BaseModel):
    x_years: list[int]
    y_years: list[int]
    cells: list[list[int]]
    earlier: list[int]


class CitedAgePublisher(BaseModel):
    publisher_id: str | None = None
    publisher_name: str | None = None
    references: int
    median: float | None = None
    p25: float | None = None
    p75: float | None = None
    older_share: float
    window_closed_share: float


class CitedAgeResponse(BaseModel):
    threshold: int
    overall: CitedAgeStats
    histogram: list[CitedAgeBucket]
    heatmap: CitedHeatmap
    publishers: list[CitedAgePublisher]


class CitedJournalRow(BaseModel):
    """One source of the filtered references."""

    source_id: str
    issn_l: str | None = None
    name: str | None = None
    source_type: str | None = None
    publisher_id: str | None = None
    publisher_name: str | None = None
    references: int
    share: float
    needs_access: int
    needs_access_share: float
    needs_access_uncovered: int = 0
    needs_access_uncovered_share: float = 0.0
    oa: CitedOaSplit
    in_deal: int
    in_deal_share: float
    deal: CitedDealBrief | None = None
    citing_authors: int
    median_age: float | None = None
    trend: CitedTrend
    in_app: bool

    # Distinct citing works behind the row; the `breadth` sort key.
    citing_works: int = 0


class CitedJournalsResponse(BaseModel):
    total: int
    rows: list[CitedJournalRow]


class CitedWorkRow(BaseModel):
    """One cited OpenAlex work and how the institution cites it."""

    w_id: str
    doi: str | None = None
    title: str | None = None
    publication_year: int | None = None
    work_type: str | None = None
    source_id: str | None = None
    source_name: str | None = None
    publisher_id: str | None = None
    publisher_name: str | None = None
    oa_status: str | None = None
    oa_url: str | None = None
    best_oa_license: str | None = None
    primary_license: str | None = None
    citing_works: int
    citing_authors: int
    is_own: bool
    in_deal: bool = False
    cited_by_count: int | None = None


class CitedWorksResponse(BaseModel):
    total: int
    rows: list[CitedWorkRow]


class CitedScenarioRow(BaseModel):
    publisher_id: str | None = None
    publisher_name: str | None = None
    references: int
    needs_access: int
    needs_access_uncovered: int
    in_deal: int
    deal: CitedDealBrief | None = None


class CitedScenarioResponse(BaseModel):
    total_references: int
    total_needs_access: int
    total_needs_access_uncovered: int
    rows: list[CitedScenarioRow]
