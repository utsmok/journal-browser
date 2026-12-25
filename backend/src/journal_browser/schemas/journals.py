"""Journal, search, recommendation, and detail Pydantic schemas."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..vocab import (
    ApcSource,
    GreenOa,
    OaType,
)
from .common import Attribution, DealOut, FunderFitOut, OpenalexOnly, StatsYear, UTAuthorship


class JournalListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    issn_l: str
    title: str | None
    publisher_name: str | None
    # Top-level parent publisher (OpenAlex lineage root, e.g. Wolters
    # Kluwer above the LWW imprint); the canonical browse/join key.
    publisher_canonical: str | None = None
    is_oa: bool | None
    is_in_doaj: bool | None
    in_scimago: bool = False
    last_active_year: int | None = None
    deal_covered: bool = False
    # True when every effective covering deal's latest cap_usage entry has
    # used >= total; free OA publishing no longer guaranteed (harvest.denorm).
    deal_cap_reached: bool = False
    works: int = 0
    oa_type: OaType = OaType.SUBSCRIPTION
    # OpenAlex venue type (journal, book series, conference, ...); NULL for
    # untyped sources.
    pub_type: str | None = None
    # Modal work language (ISO 639-1, e.g. "en"); NULL = never observed.
    language: str | None = None
    # First DOAJ license entry (row badge); the detail payload carries the
    # whole list. None = never swept or no license declared.
    license: str | None = None
    short_title: str | None = None
    homepage_url_source: str | None = None
    language_source: str | None = None
    # OpenAlex primary topic (first entry of the topics list); None when the
    # journal has no topics.
    primary_topic: str | None = None
    # The journal's APC as two concepts. The shown price is the publisher's
    # list price when one is known: apc_source says openalex or doaj,
    # apc_price is in apc_currency (EUR when an exchange rate exists, else
    # the original currency), apc_original_* keep the source amount, and
    # apc_year is the year that source was last harvested. Without a list
    # price the shown price is the mean amount paid: apc_source openapc,
    # apc_price in EUR over apc_year, the newest OpenAPC period with a
    # paid article. Sorting, the APC filter and the finder budget use the
    # shown price. The paid block (apc_low/apc_high over the newest two
    # paid periods, apc_stats per period) is filled whenever the journal
    # has paid articles. All None without any price.
    apc_source: ApcSource | None = None
    apc_currency: str | None = None
    apc_price: float | None = None
    apc_year: int | None = None
    apc_original_currency: str | None = None
    apc_original_price: float | None = None
    apc_low: float | None = None
    apc_high: float | None = None
    apc_stats: list["ApcAggregateOut"] = []
    # Present only when the list query selects a funder.
    funder_fit: FunderFitOut | None = None
    # One-line ranking explanation; filled by semantic search only
    # (services/search/explain.py). Browse rows rank by relevance score.
    why: str | None = None


class JournalSearchResponse(BaseModel):
    items: list[JournalListItem]
    total: int
    next_cursor: str | None = None
    fuzzy: bool = False
    facets: dict[str, dict[str, int]] = {}


class JournalBatchDeal(BaseModel):
    """A current deal that covers the journal for the requesting institution."""

    id: int
    publisher_name: str | None = None
    duration_text: str | None = None


class JournalBatchItem(JournalListItem):
    """List row plus what a saved-journal table needs: the names of the
    covering deals and the best green OA route."""

    deals: list[JournalBatchDeal] = []
    green_oa: GreenOa | None = None


class JournalBatchResponse(BaseModel):
    items: list[JournalBatchItem]
    #: Requested ISSN-Ls with no row in this institution's browsable corpus.
    missing: list[str]


# ── Guided Journal Finder recommendations ──────────────────────────────────


BudgetMode = Literal["none", "capped", "funder_pays", "any"]


class RecommendRequest(BaseModel):
    """Guided Journal Finder request; manuscript text is embedded locally
    and never logged or persisted."""

    title: str = Field(default="", max_length=400)
    abstract: str = Field(default="", max_length=6000)
    funder_id: int | None = None
    budget_mode: BudgetMode = "none"
    max_apc_eur: int | None = Field(default=None, ge=0, le=50000)
    prefer_institution_history: bool = True
    include_non_journals: bool = False
    limit: int = Field(default=8, ge=1, le=20)

    @model_validator(mode="after")
    def _validate_manuscript_text(self) -> "RecommendRequest":
        combined = f"{self.title.strip()} {self.abstract.strip()}".strip()
        if len(combined) < 15:
            raise ValueError(
                "Please provide at least 15 characters across the manuscript title and abstract."
            )
        return self


class RecommendDealSummary(BaseModel):
    """Active institutional deal metadata attached to a recommended journal."""

    publisher_name: str | None = None
    duration_text: str | None = None
    is_capped: bool = False
    cap_reached: bool = False
    cap_text: str | None = None
    is_discount_only: bool = False
    summary: str | None = None
    openaccess_nl_url: str | None = None


class RecommendApcDisplay(BaseModel):
    """The shown price (source, currency, price, year; JournalListItem
    explains them) and the OpenAPC paid block (low, high, and the mean of
    the newest paid period) for a recommended journal."""

    source: ApcSource | None = None
    currency: str | None = None
    price: float | None = None
    year: int | None = None
    low: float | None = None
    high: float | None = None
    mean: float | None = None


class RecommendReason(BaseModel):
    """One transparent argumentation point explaining a journal's placement."""

    kind: str
    tone: Literal["positive", "neutral", "warning"]
    label: str
    detail: str


class RecommendedJournal(BaseModel):
    """One ranked journal recommendation with transparent argumentation."""

    rank: int
    issn_l: str
    title: str | None = None
    publisher: str | None = None
    oa_type: OaType
    deal_covered: bool = False
    deal_summary: RecommendDealSummary | None = None
    similarity: float
    match_score: float
    estimated_cost_label: str
    estimated_cost_eur: float | None = None
    apc_display: RecommendApcDisplay | None = None
    funder_fit: FunderFitOut | None = None
    green_oa: str | None = None
    works: int = 0
    topics: list[str] = []
    summary: str
    reasons: list[RecommendReason] = []
    relaxed_note: str | None = None


class RecommendResponse(BaseModel):
    """Guided Journal Finder response with strict matches and relaxed fallbacks.

    Diamond matches are in ``diamond_alternatives`` and not in ``recommendations``."""

    recommendations: list[RecommendedJournal]
    diamond_alternatives: list[RecommendedJournal]
    alternatives: list[RecommendedJournal]
    candidate_pool_size: int
    strict_match_count: int
    relaxed: bool
    funder_name: str | None = None
    funder_policy_structured: bool = False
    ranking_factors: list[str]


class SimilarJournalItem(BaseModel):
    issn_l: str
    title: str | None
    publisher_name: str | None
    publisher_canonical: str | None = None
    is_oa: bool | None
    deal_covered: bool
    deal_cap_reached: bool = False
    works: int
    shared_topics: int
    # Embedding-cosine similarity (0-1); null on the shared-topic fallback.
    similarity: float | None = None
    # One-line ranking explanation (services/search/explain.py).
    why: str | None = None


class SimilarJournalsBundle(BaseModel):
    """Similar-journal lists: UT-publishing venues and deal-covered venues as
    teaser cuts, plus the general list."""

    institution: list[SimilarJournalItem]
    deals: list[SimilarJournalItem]
    all: list[SimilarJournalItem]


class NeighbourNode(BaseModel):
    """One journal in the neighbourhood map: the focus or a neighbour.
    The focus sits at the centre of the 720x460 view box, and neighbours
    sit further out the less their embedding resembles it
    (services/neighbours.py)."""

    issn_l: str
    title: str | None = None
    works: int = 0
    # Primary topic's OpenAlex subfield; the cluster color key.
    field: str | None = None
    x: float
    y: float
    # Focus-to-node signals; both sides null on the focus itself.
    similarity: float | None = None
    shared_topics: int = 0
    co_citing_works: int | None = None
    co_cosine: float | None = None
    # Which signals placed this node: "topic" and/or "cocitation".
    via: list[str] = []


class NeighbourEdge(BaseModel):
    """One map edge. kind "topic" weighs embedding cosine similarity,
    "cocitation" the works-measure cosine of the cited-reference facts."""

    a: str
    b: str
    kind: Literal["topic", "cocitation"]
    weight: float


class NeighbourhoodMap(BaseModel):
    """The journal page's neighbourhood map: the focus journal, its nearest
    neighbours by embedding similarity and by co-citation, and the edges
    between them."""

    focus: NeighbourNode
    nodes: list[NeighbourNode] = []
    edges: list[NeighbourEdge] = []


class ApcAggregateOut(BaseModel):
    """One OpenAPC period of a journal. The euro_* figures cover the paid
    articles only (amount above zero). paid_count and zero_count (€0: an
    agreement paid for the article) split article_count; the rest reported
    no amount. A NULL count or lowest amount belongs to a row migration
    0005 could not split, until the OpenAPC job rebuilds it."""

    period: int
    article_count: int
    paid_count: int | None = None
    zero_count: int | None = None
    euro_min: float | None = None
    euro_max: float | None = None
    euro_mean: float | None = None


class ApcEvidenceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    doi: str | None
    period: int | None
    euro: float | None
    is_hybrid: bool | None
    agreement: str | None
    issn_l: str | None


class ScimagojrOut(BaseModel):
    year: int
    sjr: float | None
    best_quartile: str | None
    h_index: int | None


class PreservationSource(BaseModel):
    """One archive's holdings statement about the journal, as one source
    recorded it (journal_archives row)."""

    archive: str
    # portico | doaj | crossref.
    source: str
    # The source's own status word where it has one (Portico: preserved /
    # queued); None where the source only names the archive.
    status: str | None = None
    years: str | None = None
    first_year: int | None = None
    last_year: int | None = None
    url: str | None = None


class Preservation(BaseModel):
    """Who preserves the journal's content, per the three free sources
    (Portico holdings, DOAJ persistence, Crossref work archive names).
    no_known_archive is the honest negative: none of the three lists one."""

    archives: list[PreservationSource] = []
    no_known_archive: bool = True


class OpenalexTopicOut(BaseModel):
    """Topic entry of an OpenAlex source object (sorted count desc)."""

    id: str | None = None
    display_name: str | None = None
    count: int | None = None
    score: float | None = None
    subfield: dict[str, Any] | None = None
    field: dict[str, Any] | None = None
    domain: dict[str, Any] | None = None


class OpenalexInfo(BaseModel):
    """Venue-level OpenAlex source object (topics sorted count desc, nulls last)."""

    id: str | None = None
    url: str | None = None
    cited_by_count: int | None = None
    works_count: int | None = None
    host_organization_name: str | None = None
    first_publication_year: int | None = None
    last_publication_year: int | None = None
    topics: list[OpenalexTopicOut] = []


class OpenaireTopFos(BaseModel):
    subject: str
    works: int


class OpenaireTopFunder(BaseModel):
    funder: str
    works: int


class OpenaireInfo(BaseModel):
    """OpenAIRE cross-check for one journal, over the confirmed-identity
    facts store (openaire_work_facts)."""

    matched_works: int = 0
    # Facts rows carrying a fulltext url / any usage count / the diamond
    # flag.
    with_fulltext: int = 0
    with_usage: int = 0
    diamond_works: int = 0
    # OA-color cross-check vs OpenAlex: rows where both sides state a
    # label, and how many of those disagree (case-insensitive).
    oa_color_total: int = 0
    oa_color_disagree: int = 0
    top_fos: list[OpenaireTopFos] = []
    top_funders: list[OpenaireTopFunder] = []


class CanonicalOa(BaseModel):
    """ut-metadata oa_status distribution over a journal's works."""

    gold: int = 0
    hybrid: int = 0
    green: int = 0
    bronze: int = 0
    diamond: int = 0
    closed: int = 0
    unknown: int = 0


class InstitutionMetrics(BaseModel):
    """Journal metrics over the canonical UT works population (the works
    tab's stats rows, store-enriched per DOI): fwci_avg/fwci_n/retracted
    are the "UT works" tiles. The venue-level OpenAlex numbers stay as
    separately named cross-check fields (openalex_matched, venue_fwci_*,
    venue_retracted, cited_total); the store mixes harvest populations, so
    they are not UT-works numbers. canonical_* describe the same canonical
    population when the works store is reachable (otherwise None)."""

    openalex_matched: int = 0
    venue_fwci_avg: float | None = None
    venue_fwci_n: int = 0
    venue_retracted: int = 0
    cited_total: int = 0
    fwci_avg: float | None = None
    fwci_n: int = 0
    retracted: int = 0
    # Subset of `retracted` whose Crossref check agrees
    # (work_retractions.agreement = confirmed).
    retracted_crossref: int = 0
    canonical_total: int | None = None
    canonical_retracted: int | None = None
    canonical_oa: CanonicalOa | None = None


class WorkUtAuthor(BaseModel):
    id: str
    name: str


class WorkUtGroup(BaseModel):
    name: str


class OpenaireProjectOut(BaseModel):
    """One project linked to the work by OpenAIRE (fields may be null)."""

    id: str | None = None
    funder: str | None = None
    code: str | None = None
    acronym: str | None = None


class OpenaireFactsOut(BaseModel):
    """OpenAIRE-derived facts for one work (openaire_work_facts row)."""

    views: int | None = None
    downloads: int | None = None
    openaire_id: str | None = None
    oa_url: str | None = None
    license: str | None = None
    abstract: str | None = None
    oa_color: str | None = None
    diamond: bool = False
    embargo_end: date | None = None
    fos: list[str] = []
    projects: list[OpenaireProjectOut] = []
    # Relation rows of this work in openaire_work_links (grant, other
    # versions, datasets); 0 until the links sweep first ran.
    links: int = 0


class WorkItem(BaseModel):
    id: str | None = None
    url: str | None = None
    doi: str | None = None
    title: str | None = None
    year: int | None = None
    oa_status: str | None = None
    fwci: float | None = None
    cited_by_count: int = 0
    # Which source the count came from: "openalex" on store rows,
    # "opencitations" on rows the store misses, None when neither has a
    # number. The two counts never blend.
    citation_count_source: str | None = None
    # The raw OpenCitations count whenever a work_citation_counts row
    # exists, independent of which count the row displays.
    citation_count_opencitations: int | None = None
    is_retracted: bool | None = None
    # Crossref's retraction verdict (None = no check row) and the DOI of
    # the retraction notice (work_retractions).
    retraction_crossref: bool | None = None
    retraction_notice_doi: str | None = None
    # PMCID of the Europe PMC free copy (work_fulltext_links); present
    # only when the source holds the full text (in_epmc).
    pmcid: str | None = None
    type: str | None = None
    # work_type is the canonical (Pure) type; in_openalex marks whether the
    # DOI matched a store row (OpenAlex metrics available).
    work_type: str | None = None
    in_openalex: bool | None = None
    # The work's Pure authors (roster order) and their research groups.
    ut_authors: list[WorkUtAuthor] = []
    ut_groups: list[WorkUtGroup] = []
    # OpenAIRE-derived facts; None when the work has no confirmed
    # openaire identity (no facts row).
    openaire: OpenaireFactsOut | None = None


class WorksPage(BaseModel):
    items: list[WorkItem]
    total: int
    page: int
    page_size: int


class GreenOaRoute(BaseModel):
    """One self-archiving route (per article version) as aggregated by the
    Jisc normalizer from publisher_policy[].permitted_oa."""

    locations: list[str] = []
    repositories: list[str] = []
    licenses: list[str] = []
    embargo_months: int | None = None
    conditions: list[str] = []
    additional_oa_fee: str | None = None


class GreenOaRepositoryFacts(BaseModel):
    """re3data facts for one linked green-OA repository (jisc_repositories
    re3data_* columns); present only where the repository matched re3data."""

    re3data_url: str
    certificates: list[str] = []
    pid_systems: list[str] = []
    licenses: list[str] = []


class GreenOaPolicy(BaseModel):
    """Jisc Open Policy Finder green-OA policy bundle (journals.jisc_policy
    display object + stamp columns); null when the journal was never swept."""

    in_opf: bool
    oa_prohibited: bool | None = None
    routes: dict[str, GreenOaRoute] = {}
    internal_moniker: str | None = None
    urls: list[dict[str, str]] = []
    # Route repository short name -> jisc_repositories url; names the
    # normalizer could not match are absent (frontend keeps them plain).
    repository_links: dict[str, str] = {}
    # Route repository short name -> re3data facts (certificates, PID
    # systems, data licences, registry link); keys mirror repository_links.
    repository_facts: dict[str, GreenOaRepositoryFacts] = {}
    policy_uri: str | None = None
    harvested_at: datetime | None = None


class VenueFieldProvenance(BaseModel):
    """One fused OA-model field's per-source values (bibliocanon venue
    fusion, harvest/venue_fusion.py): which source chose the value, what
    each contributing source said, and the conflict level when sources
    disagree."""

    field: str
    strategy: str
    chosen: list[str] = []
    values: dict[str, Any] = {}
    conflict: str = "none"
    dissent: list[str] = []


class IntegrityRetractionYear(BaseModel):
    """One year of the retraction window: the journal's store works and
    the flagged subset, split by how OpenAlex and Crossref compare."""

    year: int
    works: int
    flagged: int
    confirmed: int
    openalex_only: int


class IntegrityRetractions(BaseModel):
    """Retraction signals over the journal's works in the local store;
    numerator and denominator cover the same rows."""

    window_start: int
    window_end: int
    rate_per_10k: float | None = None
    works_total: int
    flagged_total: int
    confirmed_total: int
    openalex_only_total: int
    by_year: list[IntegrityRetractionYear] = []


class IntegrityHyperprolific(BaseModel):
    """Share of the journal's recent store authors whose stored OpenAlex
    profile shows more than threshold_works in one year."""

    authors: int
    hyperprolific: int
    share: float
    threshold_works: int
    window_start: int
    window_end: int


class IntegrityHijacked(BaseModel):
    """The hijacked-clone listing the journal matched (Retraction Watch
    Hijacked Journal Checker)."""

    title: str
    url: str | None = None
    original_title: str | None = None


class IntegrityDoajWithdrawal(BaseModel):
    """The journal's withdrawal from DOAJ: date and published reason."""

    withdrawn_on: str
    reason: str | None = None


class JournalIntegrity(BaseModel):
    """Per-journal integrity signals, precomputed by
    harvest/journal_integrity.py; each signal carries its own source.
    Never combined into a score: this is a signal block, not a verdict."""

    built_at: datetime | None = None
    retractions: IntegrityRetractions | None = None
    hyperprolific: IntegrityHyperprolific | None = None
    hijacked: IntegrityHijacked | None = None
    doaj_withdrawal: IntegrityDoajWithdrawal | None = None


class ChannelLevelOut(BaseModel):
    """One national register's publication level for the journal.

    registry is "jufo" (Finnish Publication Forum, level 0 to 3) or
    "hkdir" (the Norwegian register, level 0/1/2/X); year is the level's
    assessment year and url the register's record page when the register
    ids the channel (harvest/channel_levels.py)."""

    registry: Literal["jufo", "hkdir"]
    level: str
    year: int | None = None
    url: str | None = None


class TrustCheckOut(BaseModel):
    """One line of the journal's trust checklist (Think-Check-Submit
    style, routers.journals._trust_checks): what is checked, the answer
    from the stored source, and where it comes from. A source that names
    nothing answers unknown, never a failure."""

    check: Literal["doaj", "hijacked", "issn_portal", "preservation"]
    state: Literal["yes", "no", "unknown"]
    detail: str | None = None
    source: str
    url: str | None = None


class JournalTopicDiversity(BaseModel):
    """Shannon (natural log) and Gini-Simpson diversity over the
    journal's OpenAlex topic shares, labeled by subfield (see
    topics.topic_shares). None without any topic counts."""

    shannon: float | None = None
    simpson: float | None = None
    subfields: int = 0


class JournalBibliodiversity(BaseModel):
    """Per-journal bibliodiversity indicators (services/
    bibliodiversity.py, framed by Ithaka S+R "Assessing collections for
    bibliodiversity", November 2026). oa_model repeats the venue's
    classified business model (journal.oa_type vocabulary) so the block
    is self-contained."""

    language: str | None = None
    # "wikidata" for the SPARQL gap fill, "doaj" when the modal work
    # language is unknown and the first DOAJ manuscript language is
    # served, NULL for the OpenAlex sweep value.
    language_source: str | None = None
    publisher_country_code: str | None = None
    publisher_country_name: str | None = None
    # "publisher" (ROR record of the canonical publisher) or "journal"
    # (OpenAlex source country, code only).
    publisher_country_source: str | None = None
    # university_press | commercial | society_nonprofit | independent |
    # government; Jisc publisher relationship first, then the
    # host-organisation typing (host_ror_types + host_wikidata_class),
    # then ROR types (publisher_types.py owns the maps and precedence).
    # NULL stays unknown.
    publisher_type: str | None = None
    oa_model: str | None = None
    topic_diversity: JournalTopicDiversity | None = None


class AiPolicyOut(BaseModel):
    """What the journal's (or publisher's) platform host discloses about
    AI training and text and data mining, from the weekly probe
    (ai_policies). Null when no host was probed or nothing answered.

    The *_url fields are the probed source files so the page can link
    each fact; verdicts are "allow"/"disallow" for the site root per
    robots.txt agent group (null = robots.txt missing or the agent is
    not mentioned), tdm_reservation is "reserved"/"open" (TDMRep), and
    content_usage holds the aipref Content-Usage rules verbatim."""

    host: str
    gptbot: str | None = None
    ccbot: str | None = None
    google_extended: str | None = None
    claudebot: str | None = None
    star: str | None = None
    content_usage: list[dict[str, Any]] = []
    rsl_license_url: str | None = None
    tdm_reservation: str | None = None
    tdm_policy_url: str | None = None
    ai_txt_present: bool | None = None
    ai_txt_summary: str | None = None
    fetched_at: datetime | None = None
    robots_txt_url: str
    tdmrep_url: str
    ai_txt_url: str


class JournalDetailResponse(BaseModel):
    journal: JournalListItem
    issns: list[str] = []
    alternate_titles: list[str] = []
    topics: list[Any] = []
    apc_prices: list[Any] = []
    summary_stats: dict[str, Any] | None = None
    counts_by_year: list[Any] = []
    homepage_url: str | None = None
    doaj_homepage_url: str | None = None
    # Which source filled the served homepage: "doaj" when the DOAJ URL
    # wins, else journals.homepage_url_source ("wikidata" gap fill, NULL
    # = the OpenAlex sweep).
    homepage_url_source: str | None = None
    # journals.language_source: "wikidata" for the SPARQL gap fill, NULL
    # for the OpenAlex modal work language.
    language_source: str | None = None
    # DOAJ journal-record details (harvest/doaj.py); None = never swept.
    doaj_licenses: list[str] = []
    doaj_persistence: list[str] = []
    doaj_languages: list[str] = []
    doaj_subjects: list[str] = []
    doaj_oa_start: int | None = None
    doaj_boai: bool | None = None
    doaj_review_process: str | None = None
    # Principles-of-Transparency fields from the same DOAJ record
    # (harvest/doaj.py -> journals.doaj_principles); None = never swept.
    doaj_principles: dict[str, Any] | None = None
    # ISO 4 abbreviation from the ISSN LTWA table (approximate; shown as
    # secondary text only).
    short_title: str | None = None
    # Crossref journal record (deal-covered + recommended journals only;
    # NULL = not fetched or Crossref does not know the journal).
    crossref_dois_by_year: dict[str, int] = {}
    crossref_coverage: dict[str, float] = {}
    crossref_harvested_at: datetime | None = None
    # Open Access NL deals-profile slug of the journal's (canonical)
    # publisher; None when the publisher is not in their registry.
    openaccess_nl_slug: str | None = None
    type: str | None = None
    harvested_at: datetime | None = None
    deals: list[DealOut] = []
    stats: list[StatsYear] = []
    stats_totals: dict[str, int] = {}
    scimagojr: list[ScimagojrOut] = []
    # Archive holdings from Portico, DOAJ and Crossref work deposits
    # (journal_archives, jobs/harvest_preservation.py).
    preservation: Preservation = Preservation()
    apc_aggregates: list[ApcAggregateOut] = []
    apc_evidence: list[ApcEvidenceOut] = []
    openalex: OpenalexInfo | None = None
    openaire: OpenaireInfo = OpenaireInfo()
    green_oa: GreenOaPolicy | None = None
    # Present only when the detail query passes ?funder=<jisc funder id>.
    funder_fit: FunderFitOut | None = None
    institution_metrics: InstitutionMetrics
    # Bibliodiversity indicators over stored columns (services/
    # bibliodiversity.py).
    bibliodiversity: JournalBibliodiversity = JournalBibliodiversity()
    # Who at this institution authors the journal's canonical works.
    ut_authorship: UTAuthorship
    # Store works in this journal missing from the Pure population.
    openalex_only: OpenalexOnly
    # National register publication levels (JUFO, HK-dir; empty when the
    # journal is in neither register).
    channel_levels: list[ChannelLevelOut] = []
    # Compiled trust checklist (Think-Check-Submit style); one line per
    # check, unknown when no stored source answers it.
    trust_checks: list[TrustCheckOut] = []
    venue_provenance: list[VenueFieldProvenance] = []
    # Transparency and integrity signals (precomputed; see JournalIntegrity).
    integrity: JournalIntegrity | None = None
    # AI-training / TDM policy of the journal's host, falling back to the
    # publisher platform host (routers.journals._ai_policy_for_journal).
    ai_policy: AiPolicyOut | None = None
    attribution: dict[str, Attribution] = {}
