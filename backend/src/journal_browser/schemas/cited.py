"""Cited-works dashboard response schemas (docs/plans/cited-works-dashboard.md).

Every number counts `cited_reference_facts` rows through the selected
unit; shapes follow .audit/cited-works-api-contract.md.
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .common import FacetCount

#: OA groups every split and trend part names; "unknown" covers a null
#: oa_status (not fetched yet, or a 404).
OaGroups = Literal["gold", "hybrid", "diamond", "bronze", "green", "closed", "unknown"]

#: What one row of a cited table counts.
CitedUnit = Literal["references", "cited", "citing", "authors"]

#: Content kind of a reference (vocab.CitedKind); "unknown" covers rows
#: not yet stamped (kind NULL).
CitedKindName = Literal["serial", "book", "repository", "unknown"]

#: Work-unit level (cited_work_units.level).
CitedUnitLevel = Literal["faculty", "group", "institute"]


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
    """Per citing year, in the selected unit. A value is null when the
    year has too few references for a share (the open trend's floor)."""

    years: list[int] = []
    values: list[float | None] = []


class CitedCoverage(BaseModel):
    """How much of the citable population the harvest has covered; ignores
    the query filters. `from_year` is the harvest window setting
    (cited_works_from_year), independent of the query filters."""

    from_year: int
    pure_works: int
    matched_works: int
    citing_works_with_refs: int
    #: Citing works whose list came from OpenAlex, and from the article's
    #: own reference list in Europe PMC (a work can be in both).
    lists_from_openalex: int = 0
    lists_from_jats: int = 0
    lists_from_both: int = 0
    #: Citing works without a list, by state: the article's own document
    #: lists no references, no document could be read, not read yet.
    refs_empty: int = 0
    refs_unreadable: int = 0
    refs_not_asked: int = 0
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
    # References a current read deal covers.
    in_read: int = 0
    in_read_share: float = 0.0
    oa: CitedOaSplit
    citing_authors: int
    citing_works: int = 0


class CitedYearRange(BaseModel):
    min: int | None = None
    max: int | None = None
    #: The last citing year the harvest counts as complete: the previous
    #: calendar year, or the `cited_complete_through_year` setting when
    #: lower. Years above it are only counted when a request sends
    #: `partial=true`.
    complete_max: int | None = None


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
    read: list[FacetCount] = []
    lang: list[FacetCount] = []
    ctype: list[FacetCount] = []
    units: list[FacetCount] = []
    kind: list[FacetCount] = []


class CitedAccessKind(BaseModel):
    """Needs-access and read coverage of one content kind."""

    kind: CitedKindName
    references: int
    needs_access: int
    read_covered: int
    uncovered: int


class CitedSummaryResponse(BaseModel):
    coverage: CitedCoverage
    totals: CitedTotals
    year_range: CitedYearRange
    facets: CitedFacets
    #: Per content kind: references, needs access, read coverage, gap.
    access: list[CitedAccessKind] = []
    #: Share of citing works with a unit at the filter's level (units
    #: filter dropped), when a unit level is in use; None otherwise.
    unit_coverage: float | None = None


class CitedImprint(BaseModel):
    """One host organization under a publisher."""

    id: str | None = None
    name: str | None = None
    references: int
    needs_access: int
    oa: CitedOaSplit


class CitedReadAgreementBrief(BaseModel):
    """A read agreement serving any reference of one publisher."""

    id: int
    name: str | None = None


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
    in_read: int = 0
    in_read_share: float = 0.0
    deal: CitedDealBrief | None = None
    read_agreements: list[CitedReadAgreementBrief] = []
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
    in_read: int
    read_deal_name: str | None = None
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
    in_read: int = 0
    in_read_share: float = 0.0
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


class CitedOaTrendPoint(BaseModel):
    """One year of the whole-selection open-access trend."""

    year: int
    references: int
    #: References with a known oa_status; the denominator of every share.
    known: int
    oa: CitedOaSplit
    #: References that need access with and without current read access.
    needs_read: int
    needs_uncovered: int


class CitedOaTrendRow(BaseModel):
    """One unit, publisher or read agreement across the trend years.

    `open_share` divides the references that need no access by `known`;
    `reliance` divides the covered needs-access references by `known`. A
    year with fewer than 30 known references is null. `*_first` and
    `*_last` average the first two and last two complete years, so the
    incomplete current year never moves them."""

    key: str
    name: str | None = None
    references: int
    open_share: list[float | None]
    reliance: list[float | None]
    open_first: float | None = None
    open_last: float | None = None
    reliance_first: float | None = None
    reliance_last: float | None = None


class CitedOaTrendResponse(BaseModel):
    """The open-access trend with the read-agreement reliance."""

    axis: Literal["citing", "published"]
    years: list[int]
    #: References published before 1990 on the published axis, else 0.
    earlier: int = 0
    series: list[CitedOaTrendPoint]
    rows: list[CitedOaTrendRow]


class CitedReadSplit(BaseModel):
    """Read access within one bucket: needs-access references with and
    without current read access, plus the references that need no
    access (`open`)."""

    covered: int = 0
    uncovered: int = 0
    open: int = 0


class CitedAgeBucket(BaseModel):
    label: str
    max_age: int | None = None
    oa: CitedOaSplit
    read: CitedReadSplit = Field(default_factory=CitedReadSplit)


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
    # The read deal covering the most references of this source, named.
    read_deal_name: str | None = None
    in_read: int = 0
    in_read_share: float = 0.0
    citing_authors: int
    median_age: float | None = None
    trend: CitedTrend
    in_app: bool

    # Distinct citing works behind the row; the `breadth` sort key.
    citing_works: int = 0
    # Row share within the selection / row share for the whole
    # institution, same filters minus units; null without a units filter.
    relative_share: float | None = None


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
    read_deal_name: str | None = None
    in_read: bool = False
    cited_by_count: int | None = None


class CitedWorksResponse(BaseModel):
    total: int
    rows: list[CitedWorkRow]


class CitedAgreementRow(BaseModel):
    """One current read agreement and what it serves in the selection."""

    id: int
    name: str
    kind: Literal["read_only", "read_publish"]
    evidence: str
    publisher_name: str | None = None
    #: The linked publishing deal of a read_publish contract.
    deal: CitedDealBrief | None = None
    publisher_id: str | None = None
    references: int
    needs_access_served: int
    share: float
    citing_works: int
    faculties: int
    groups: int
    median_age: float | None = None
    trend: CitedTrend
    #: Every reference to this agreement's publisher in the selection,
    #: served or not.
    publisher_references: int
    #: References to the publisher whose OA status is an open group.
    open_references: int
    #: Open share of `publisher_references`; null with no references.
    open_share: float | None = None
    #: Open share per citing year present in the selection; a year stays
    #: null below the 30-references floor.
    open_trend: CitedTrend | None = None


class CitedAgreementsResponse(BaseModel):
    #: Needs-access references served by all listed agreements together;
    #: the denominator of each row's `share`.
    served_needs_access: int
    rows: list[CitedAgreementRow]


class CitedUnitProfileYear(BaseModel):
    """One citing year of a unit's profile."""

    year: int
    citing_works: int
    references: int
    refs_per_work: float
    needs_access_share: float
    read_covered_share: float
    median_age: float | None = None
    oa: CitedOaSplit


class CitedUnitJournal(BaseModel):
    """One top journal of a unit, with its share and relative share
    against the university (null below 20 references in the unit)."""

    source_id: str
    name: str | None = None
    references: int
    share: float
    relative_share: float | None = None


class CitedMixPeriods(BaseModel):
    """The two journal-mix periods (year ranges, inclusive)."""

    a_from: int
    a_to: int
    b_from: int
    b_to: int


class CitedMixRow(BaseModel):
    """One journal's share in each mix period and the change (a fraction;
    the frontend multiplies by 100 for percentage points)."""

    source_id: str
    name: str | None = None
    share_a: float
    share_b: float
    change: float


class CitedMixSimilarityPoint(BaseModel):
    """Cosine similarity of the unit's journal shares with the previous
    year (1.0 for the first year with no predecessor)."""

    year: int
    similarity: float


class CitedUnitProfileResponse(BaseModel):
    level: CitedUnitLevel
    unit: str
    years: list[CitedUnitProfileYear]
    top_journals: list[CitedUnitJournal]
    mix_periods: CitedMixPeriods
    mix: list[CitedMixRow]
    mix_similarity: list[CitedMixSimilarityPoint]


class CitedScenarioExcluded(BaseModel):
    """Uncovered needs-access references the serial ranking leaves out:
    not attributable to a publisher's collection."""

    unknown: int = 0
    repository: int = 0
    book: int = 0


class CitedScenarioRow(BaseModel):
    publisher_id: str | None = None
    publisher_name: str | None = None
    references: int
    needs_access: int
    # Uncovered needs-access references of kind serial (the ranking key).
    needs_access_uncovered: int
    in_deal: int
    deal: CitedDealBrief | None = None


class CitedScenarioResponse(BaseModel):
    total_references: int
    total_needs_access: int
    total_needs_access_uncovered: int
    rows: list[CitedScenarioRow]
    excluded: CitedScenarioExcluded = Field(default_factory=CitedScenarioExcluded)


class CitedCitingRow(BaseModel):
    """One UT citing work with its references inside the filters."""

    pure_uuid: str
    doi: str | None = None
    title: str | None = None
    year: int
    type: str | None = None
    #: Journal the work appeared in: the catalogue title for its ISSN-L,
    #: else the name of the OpenAlex source (a conference's proceedings,
    #: a book series) when the work has no journal ISSN-L.
    journal_title: str | None = None
    issn_l: str | None = None
    #: '; '-joined distinct faculty names of the work's authors.
    faculties: str | None = None
    references: int
    #: Distinct cited journals/sources behind those references.
    journals: int
    #: Share of the work's references covered by a current read deal.
    read_covered_share: float | None = None


class CitedCitingResponse(BaseModel):
    total: int
    rows: list[CitedCitingRow]


class CitedCitingJournalRow(BaseModel):
    """One journal the citing works appeared in, with what its works
    reference. `title` is the catalogue title of `issn_l`. Works without
    a journal ISSN-L are grouped by the name of their OpenAlex source (a
    conference's proceedings, a book series) with `issn_l` None; works
    with neither share the row where both are None."""

    issn_l: str | None = None
    title: str | None = None
    citing_works: int
    references: int
    #: References divided by citing works.
    references_per_work: float
    #: Distinct cited journals/sources behind those references.
    cited_journals: int
    #: Share of the references covered by a current read deal.
    read_covered_share: float


class CitedCitingJournalsResponse(BaseModel):
    total: int
    rows: list[CitedCitingJournalRow]


class CitedCoverageRow(BaseModel):
    """Harvest coverage of one citing year, per unit when the units filter
    selects units. `faculty` holds the unit name at the selected level."""

    year: int
    faculty: str | None = None
    pure_works: int
    with_doi: int
    openalex_matched: int
    with_references: int
    references: int


class CitedCoverageResponse(BaseModel):
    rows: list[CitedCoverageRow]


#: Status of one supplied DOI in the paste box.
CitedDoiStatus = Literal[
    "ok", "not_in_pure", "no_openalex_match", "no_references", "outside_filters"
]


class CitedDoiMatchRow(BaseModel):
    doi: str
    status: CitedDoiStatus
    pure_uuid: str | None = None


class CitedDoiMatchResponse(BaseModel):
    rows: list[CitedDoiMatchRow]


class CitedReferencesExportRequest(BaseModel):
    """DOIs of the citing works an export restricts itself to."""

    dois: Annotated[list[str], Field(max_length=20_000)]


class CitedExportTooLarge(BaseModel):
    """413 of a references export: the selection holds more reference
    rows than one workbook or CSV."""

    message: str
    count: int
    limit: int


class CitedCocitationFocus(BaseModel):
    source_id: str | None = None
    issn_l: str | None = None
    name: str | None = None
    publisher: str | None = None
    citing_works: int
    references: int


class CitedCocitationRow(BaseModel):
    """One journal co-cited with the focus."""

    source_id: str
    issn_l: str | None = None
    name: str | None = None
    publisher_name: str | None = None
    source_type: str | None = None
    co_citing_works: int
    citing_works: int
    cosine: float
    jaccard: float
    share_of_focus: float
    in_publishing_deal: bool
    read_access: str | None = None


class CitedCocitationEmbeddingRow(BaseModel):
    """One embedding-based similar journal (services/search/similar.py)
    annotated with its co-citation rank and co-citing works; both are
    null when the journal is not among the co-cited ones."""

    issn_l: str | None = None
    name: str | None = None
    publisher_name: str | None = None
    similarity: float | None = None
    cocitation_rank: int | None = None
    co_citing_works: int | None = None


class CitedCocitationOverlap(BaseModel):
    """Overlap between the top-k of the embedding list and the co-citation
    list, by ISSN-L."""

    k: int
    shared: int
    jaccard_at_k: float


class CitedCocitationResponse(BaseModel):
    focus: CitedCocitationFocus
    measure: Literal["works", "references"]
    rows: list[CitedCocitationRow]
    #: Embedding-based similar journals with each item's co-citation rank
    #: and co-citing works added; null when the focus has no ISSN-L in the
    #: journals catalogue, [] when it has one but no neighbours.
    embedding: list[CitedCocitationEmbeddingRow] | None = None
    overlap: CitedCocitationOverlap | None = None


class CitedCocitationSearchRow(BaseModel):
    source_id: str
    issn_l: str | None = None
    name: str | None = None
    citing_works: int


class CitedCocitationSearchResponse(BaseModel):
    rows: list[CitedCocitationSearchRow]


class CitedCocitationPairRow(BaseModel):
    """One journal pair of the co-citation matrix CSV."""

    source_a: str
    source_b: str
    name_a: str | None = None
    name_b: str | None = None
    issn_l_a: str | None = None
    issn_l_b: str | None = None
    co_citing_works: int
    cosine: float


class CitedCocitationPairsResponse(BaseModel):
    rows: list[CitedCocitationPairRow]
