import type { components, operations } from "./api-types";
import type { LabelT } from "./work-type";
import { trackApiError } from "./usage/tracker";

type Schemas = components["schemas"];
type Operations = operations;

export type JournalListItem = Schemas["JournalListItem"];

export type DealLink = Schemas["DealLinkOut"];

export type DealOut = Schemas["DealOut"];

/** A deal contract PDF converted to markdown blocks (docs renderer shape). */
export type ContractTextOut = Schemas["ContractTextOut"];

export type ContractTextIndexRow = Schemas["ContractTextIndexRow"];

/** One read agreement of the institution, with its match rules and the
 * cited-reference stats of the last three complete citing years. */
export type ReadDealOut = Schemas["ReadDealOut"];
export type ReadDealRuleOut = Schemas["ReadDealRuleOut"];

export type JournalDetailResponse = Schemas["JournalDetailResponse"];
export type JournalIntegrity = Schemas["JournalIntegrity"];

export type JournalSearchResponse = Schemas["JournalSearchResponse"];

/** List row plus the covering deals' names and the best green OA route. */
export type JournalBatchItem = Schemas["JournalBatchItem"];

export type JournalBatchResponse = Schemas["JournalBatchResponse"];

/** Three similar-journal cuts: institution-publishing venues, deal-covered venues, and the general list. */
export type SimilarJournalsBundle = Schemas["SimilarJournalsBundle"];

/** The journal page's neighbourhood map: focus, neighbours, edges. */
export type NeighbourhoodMap = Schemas["NeighbourhoodMap"];
export type NeighbourNode = Schemas["NeighbourNode"];

export type OpenalexTopic = Schemas["OpenalexTopicOut"];

export type OpenalexSource = Schemas["OpenalexInfo"];

/** Institution work metrics computed from OpenAlex works. */
export type InstitutionMetrics = Schemas["InstitutionMetrics"];

export type WorksPage = Schemas["WorksPage"];

/** OpenAIRE cross-check facts for one journal. */
export type OpenaireInfo = Schemas["OpenaireInfo"];

export type LimitationOut = Schemas["LimitationOut"];
export type FreshnessResponse = Schemas["FreshnessResponse"];
export type BibliodiversityResponse = Schemas["BibliodiversityResponse"];
export type BibliodiversityShare = Schemas["BibliodiversityShare"];
export type StatsYear = Schemas["StatsYear"];
export type OpenalexOnly = Schemas["OpenalexOnly"];
export type PartsRollup = Schemas["PartsRollup"];
export type CrisGapsResponse = Schemas["CrisGapsResponse"];
export type FunderListItem = Schemas["FunderListItem"];
export type FunderSearchResponse = Schemas["FunderSearchResponse"];
export type FunderDetailResponse = Schemas["FunderDetailResponse"];
export type FunderAwardItem = Schemas["FunderAwardItem"];
export type FunderAwardsResponse = Schemas["FunderAwardsResponse"];
export type FunderFitOut = Schemas["FunderFitOut"];
export type ComplianceRouteOut = Schemas["ComplianceRouteOut"];
export type ComplianceFallbackOut = Schemas["ComplianceFallbackOut"];
export type JournalComplianceResponse = Schemas["JournalComplianceResponse"];
export type Attribution = Schemas["Attribution"];

// --- Collaboration partners (ROR-identified co-author institutions) ---

export type CollaborationPartner = Schemas["CollaborationPartner"];
export type CollaborationSearchResponse = Schemas["CollaborationSearchResponse"];
export type CollaborationFacets = Schemas["CollaborationFacets"];
/** The row the API sends for one partner on the map, in field order. */
type CollaborationMapRow = Schemas["CollaborationMapResponse"]["items"][number];

/**
 * One partner with coordinates. The API sends a row per partner to keep
 * the map payload small; fetchCollaborationMap turns each row into this.
 */
export type CollaborationMapPoint = {
  ror: string;
  name: string;
  country_code: string | null;
  city: string | null;
  org_type: string;
  lat: number;
  lng: number;
  works: number;
  corresponding_works: number;
  home_corresponding_works: number;
  oa_share: number | null;
};

export type CollaborationMapResponse = {
  items: CollaborationMapPoint[];
  unmapped: number;
};
export type CollaborationDetailResponse = Schemas["CollaborationDetailResponse"];
export type CollaborationWork = Schemas["CollaborationWork"];
export type CollaborationWorksResponse = Schemas["CollaborationWorksResponse"];
export type CollaborationTrendYear = Schemas["CollaborationTrendYear"];
export type PartnerSummary = Schemas["PartnerSummary"];

/** Multi-select filters. The API splits each of them on "|". */
export const COLLAB_MULTI_KEYS = [
  "type",
  "country",
  "faculty",
  "oa_status",
  "topic",
  "funder",
  "project",
  "source",
] as const;
export type CollabMultiKey = (typeof COLLAB_MULTI_KEYS)[number];

export type CollaborationSort =
  | "works"
  | "name"
  | "corresponding_works"
  | "home_corresponding_works"
  | "oa_share";
export type CollaborationLevel = "faculty" | "group" | "institute";
export type CollaborationSize = "standard" | "small" | "all";
export type CollaborationLead = "all" | "home" | "partner";

/** Filters shared by the partner list, map, detail and works endpoints. */
export type CollaborationSearchParams = {
  q?: string;
  year_from?: number;
  year_to?: number;
  level?: CollaborationLevel;
  size?: CollaborationSize;
  rollup?: boolean;
  lead?: CollaborationLead;
  min_works?: number;
  shares_deals?: boolean;
  sort?: CollaborationSort;
  dir?: "asc" | "desc";
} & Partial<Record<CollabMultiKey, string[]>>;

export const COLLAB_PAGE_SIZE = 25;

function collabParams(p: CollaborationSearchParams): Record<string, string | undefined> {
  return {
    q: p.q?.trim() || undefined,
    year_from: p.year_from === undefined ? undefined : String(p.year_from),
    year_to: p.year_to === undefined ? undefined : String(p.year_to),
    level: p.level,
    size: p.size && p.size !== "standard" ? p.size : undefined,
    rollup: p.rollup === false ? "false" : undefined,
    lead: p.lead && p.lead !== "all" ? p.lead : undefined,
    min_works: p.min_works && p.min_works > 1 ? String(p.min_works) : undefined,
    shares_deals: p.shares_deals ? "true" : undefined,
    sort: p.sort,
    dir: p.dir,
    type: p.type?.join("|"),
    country: p.country?.join("|"),
    faculty: p.faculty?.join("|"),
    oa_status: p.oa_status?.join("|"),
    topic: p.topic?.join("|"),
    funder: p.funder?.join("|"),
    project: p.project?.join("|"),
    source: p.source?.join("|"),
  };
}

export function collaborationsRequest(
  inst: string,
  p: CollaborationSearchParams,
  offset: number,
): ApiRequest {
  return {
    path: `/${inst}/collaborations`,
    query: { ...collabParams(p), offset, limit: COLLAB_PAGE_SIZE, include_credits: "false" },
  };
}

export function fetchCollaborations(
  inst: string,
  p: CollaborationSearchParams,
  offset: number,
  signal?: AbortSignal,
) {
  return getRequest<CollaborationSearchResponse>(collaborationsRequest(inst, p, offset), signal);
}

function collaborationMapRequest(inst: string, p: CollaborationSearchParams): ApiRequest {
  return { path: `/${inst}/collaborations/map`, query: collabParams(p) };
}

/** The map endpoint sends compact rows; the page reads named points. */
function toCollaborationMap(data: Schemas["CollaborationMapResponse"]) {
  const toPoint = ([
    ror,
    name,
    country_code,
    city,
    org_type,
    lat,
    lng,
    works,
    corresponding_works,
    home_corresponding_works,
    oa_share,
  ]: CollaborationMapRow) => ({
    ror,
    name,
    country_code,
    city,
    org_type,
    lat,
    lng,
    works,
    corresponding_works,
    home_corresponding_works,
    oa_share,
  });
  return { items: data.items.map(toPoint), unmapped: data.unmapped };
}

export function fetchCollaborationMap(
  inst: string,
  p: CollaborationSearchParams,
  signal?: AbortSignal,
) {
  return getRequest<Schemas["CollaborationMapResponse"]>(
    collaborationMapRequest(inst, p),
    signal,
  ).then(toCollaborationMap);
}

export function collaborationRequest(
  inst: string,
  ror: string,
  p: CollaborationSearchParams,
): ApiRequest {
  return {
    path: `/${inst}/collaborations/${encodeURIComponent(ror)}`,
    query: { ...collabParams(p), include_works: "false" },
  };
}

export function fetchCollaboration(
  inst: string,
  ror: string,
  p: CollaborationSearchParams,
  signal?: AbortSignal,
) {
  return getRequest<CollaborationDetailResponse>(collaborationRequest(inst, ror, p), signal);
}

export function collaborationWorksRequest(
  inst: string,
  ror: string,
  p: CollaborationSearchParams,
  offset: number,
  limit: number = COLLAB_PAGE_SIZE,
): ApiRequest {
  return {
    path: `/${inst}/collaborations/${encodeURIComponent(ror)}/works`,
    query: { ...collabParams(p), offset, limit },
  };
}

export function fetchCollaborationWorks(
  inst: string,
  ror: string,
  p: CollaborationSearchParams,
  offset: number,
  limit: number = COLLAB_PAGE_SIZE,
  signal?: AbortSignal,
) {
  return getRequest<CollaborationWorksResponse>(
    collaborationWorksRequest(inst, ror, p, offset, limit),
    signal,
  );
}

function collabCsvHref(inst: string, p: CollaborationSearchParams, tail: string): string {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(collabParams(p))) {
    if (value) qs.set(key, value);
  }
  const query = qs.toString();
  return `/api/v1/${inst}/collaborations${tail}${query ? `?${query}` : ""}`;
}

/** CSV export of the filtered partner list, or of one partner's works with
 * `ror`. The anchor goes through the same /api proxy as apiGet. */
export function collaborationCsvHref(
  inst: string,
  p: CollaborationSearchParams,
  ror?: string,
): string {
  return collabCsvHref(inst, p, ror ? `/${encodeURIComponent(ror)}/works.csv` : "/partners.csv");
}

/** CSV export of the per-year trend: collaborative works by partner
 * organisation type, location and open access status. */
export function collaborationTrendCsvHref(inst: string, p: CollaborationSearchParams): string {
  return collabCsvHref(inst, p, "/trend.csv");
}

export type BudgetMode = NonNullable<Schemas["RecommendRequest"]["budget_mode"]>;
export type RecommendRequest = Schemas["RecommendRequest"];
export type RecommendResponse = Schemas["RecommendResponse"];
export type RecommendedJournal = Schemas["RecommendedJournal"];
export type RecommendReason = Schemas["RecommendReason"];
export type RecommendDealSummary = Schemas["RecommendDealSummary"];
export type RecommendApcDisplay = Schemas["RecommendApcDisplay"];

// --- Author profiles (Pure-based, per institution) ---

export type AuthorSearchItem = Schemas["AuthorItem"];

export type AuthorFacetBucket = Schemas["AuthorFacet"];

/** Author search ordering; the backend default is works_desc. Derived from
 * the generated enum in search_authors (GET /{inst}/authors). */
type AuthorsSearchQuery = NonNullable<
  Operations["search_authors_api_v1__institution_code__authors_get"]["parameters"]["query"]
>;
export type AuthorSearchSort = NonNullable<AuthorsSearchQuery["sort"]>;

export type AuthorSearchResponse = Schemas["AuthorSearchResponse"];

/** Sort, paging, and publication-year options for fetchAuthors. */
export type AuthorFetchOptions = {
  sort?: AuthorSearchSort;
  offset?: number;
  limit?: number;
  /** Publication-year range (global year lens; server clamps to the data window). */
  year_from?: number;
  year_to?: number;
};

/** Author search facet filters; arrays are comma-joined in the query string. */
export type AuthorSearchFilters = {
  faculty?: string[];
  org?: string[];
  has_orcid?: "yes" | "no";
  /** Publication-count strata: "1-4" | "5-19" | "20-49" | "50+". */
  works?: string[];
  /** Recency buckets: "2025-2026" | "2022-2024" | "2020-2021" | "none". */
  last_pub?: string[];
  topic?: string[];
};

export type AuthorSimilarJournal = Schemas["AuthorSimilarJournal"];

/** Roster author matched on a gap work's OpenAlex authorships. */
export type UtAuthorAttribution = Schemas["UtAuthorAttribution"];

/** Compact parent-work reference of an OpenAlex-side row ({id, name, rel}). */
export type WorkParent = Schemas["WorkParent"];

export type AuthorProfile = Schemas["AuthorProfileResponse"];

export type SortKey = "relevance" | "title" | "publisher" | "institution_works" | "topic" | "apc";

/** Journals search scope. The backend validates this as a regex pattern, so
 * the generated types carry it as `string`; the union mirrors
 * `^(all|title|publisher|topic)$` in openapi.json. Named JournalsSearchIn to
 * avoid the generated usage-event schema SearchIn. */
export type JournalsSearchIn = "all" | "title" | "publisher" | "topic";

/** Publication-year range params accepted by the works/profile/detail/CSV
 * endpoints; the global year lens feeds these. */
export type YearParams = { year_from?: number; year_to?: number };

export type JournalSearchParams = {
  q?: string;
  search_in?: JournalsSearchIn;
  deal?: "any" | "covered" | "not_covered";
  deal_id?: number;
  oa?: boolean;
  doaj?: boolean;
  publisher?: string;
  has_apc?: boolean;
  has_works?: boolean;
  topic?: string;
  /** Comma-separated multi-select, OR'd server-side. */
  oa_type?: string;
  /** OpenAlex venue type filter: "journal", "book series", ... */
  pub_type?: string;
  /** Modal journal language, comma-separated ISO 639-1 codes ("en"). */
  language?: string;
  /** Pipe-separated DOAJ license names ("CC BY"), OR-combined server-side. */
  license?: string;
  /** Pipe-separated zero-shot scope labels, OR-combined server-side. */
  scope_tag?: string;
  /** Only journals whose DOAJ record names a digital-preservation service. */
  preserved?: boolean;
  /** Self-archiving route per Jisc: "submitted" | "accepted" | "published" | "none". */
  green_oa?: string;
  /** Jisc OPF funder id; annotates rows with funder_fit. */
  funder?: number;
  /** Funder-fit tier filter; needs `funder` set. */
  funder_fit?: string;
  /** Publication-year range start (global year lens; server clamps to the data window). */
  year_from?: number;
  /** Publication-year range end (global year lens; server clamps to the data window). */
  year_to?: number;
  /** Only journals with works in the current or previous year; on by default. */
  active?: boolean;
  /** Only journals on a curated list (Scimago, DOAJ, deal, national lists); on by default. */
  vouched?: boolean;
  sort?: SortKey;
  /** Sort direction; omitted = each key's natural direction. */
  dir?: "asc" | "desc";
  cursor?: string;
  limit?: number;
  include_facets?: boolean;
};

/** Error with an HTTP status; message stays technical (console only). */
export class ApiError extends Error {
  status: number;
  /** The counts of a 413 from the references exports, when the server sent them. */
  tooLarge?: Pick<CitedExportTooLarge, "count" | "limit">;
  constructor(status: number, path: string) {
    super(`API ${status} on ${path}`);
    this.name = "ApiError";
    this.status = status;
  }
}

/**
 * Human copy for fetch failures; the raw error is already in the console
 * (apiGet logs it). Maps the statuses the UI can actually hit. Sentences
 * live under common.errors.
 */
export function errorMessage(t: LabelT, err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 400 || err.status === 422) return t("errors.badRequest");
    if (err.status === 404) return t("errors.notFound");
    if (err.status >= 500) return t("errors.server");
  }
  return t("errors.unknown");
}

function combinedSignal(
  signal?: AbortSignal,
  timeoutMs: number = 30_000,
): { signal: AbortSignal; cleanup: () => void } {
  const timeout = AbortSignal.timeout(timeoutMs);
  if (!signal) return { signal: timeout, cleanup: () => {} };
  if (typeof AbortSignal.any === "function") {
    return { signal: AbortSignal.any([signal, timeout]), cleanup: () => {} };
  }
  const controller = new AbortController();
  const abort = () => controller.abort(signal.reason);
  if (signal.aborted) {
    controller.abort(signal.reason);
    return { signal: controller.signal, cleanup: () => {} };
  }
  signal.addEventListener("abort", abort, { once: true });
  const timer = setTimeout(
    () => controller.abort(new DOMException("TimeoutError", "TimeoutError")),
    timeoutMs,
  );
  return {
    signal: controller.signal,
    cleanup: () => {
      signal.removeEventListener("abort", abort);
      clearTimeout(timer);
    },
  };
}

/** GET helper against the same-origin /api proxy (next.config.mjs rewrites). */
export async function apiGet<T>(
  path: string,
  params?: Record<string, string | number | boolean | undefined | null>,
  signal?: AbortSignal,
): Promise<T> {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params ?? {})) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  const qs = search.toString();
  const reqSignal = combinedSignal(signal);
  try {
    const res = await fetch(`/api/v1${path}${qs ? `?${qs}` : ""}`, {
      cache: "no-store",
      // A hung backend must surface as an error, not endless skeletons.
      signal: reqSignal.signal,
    });
    if (!res.ok) {
      console.error(`API ${res.status} on ${path}`);
      trackApiError("GET", path, res.status);
      throw new ApiError(res.status, path);
    }
    return (await res.json()) as T;
  } catch (err) {
    if (!(err instanceof ApiError) && !signal?.aborted) {
      console.error(`Fetch failed on ${path}: ${err instanceof Error ? err.message : String(err)}`);
    }
    throw err;
  } finally {
    reqSignal.cleanup();
  }
}

/** Query-string values of a backend GET; null, undefined and "" are dropped. */
export type ApiQuery = Record<string, string | number | boolean | null | undefined>;

/**
 * One backend GET as plain data: the path after /api/v1 and its query. The
 * browser hooks send it with getRequest; a server render sends the same
 * request with fetchForRender (lib/server-fetch) and seeds the cache under the
 * hook's key, so the server-rendered and browser-fetched documents match.
 */
export type ApiRequest = { path: string; query?: ApiQuery };

/** apiGet for a request built by one of the *Request builders below. */
export function getRequest<T>(request: ApiRequest, signal?: AbortSignal): Promise<T> {
  return apiGet<T>(request.path, request.query, signal);
}

/** Journal search: full-text and filtered, or "journals like this text". */
export function journalsRequest(
  inst: string,
  params: JournalSearchParams,
  semantic: boolean,
): ApiRequest {
  if (!semantic) return { path: `/${inst}/journals`, query: { ...params } };
  // Free-text "journals like this description": embeddings, not FTS.
  // Filter/sort params do not apply to the vector ranking, but the cursor
  // does: the endpoint pages by offset into its ranking. The eligibility
  // toggles apply too; both are server-side defaults, so they travel only
  // when switched off.
  return {
    path: `/${inst}/journals/semantic-search`,
    query: {
      q: params.q ?? "",
      limit: params.limit ?? 40,
      cursor: params.cursor,
      active: params.active,
      vouched: params.vouched,
    },
  };
}

/** The filter part of a journal search: facets ignore paging, sort, and the
 * free text, so a zero-hit query still shows which values exist. */
export function facetFilters(params: JournalSearchParams): JournalSearchParams {
  const { cursor: _c, sort: _s, limit: _l, q: _q, search_in: _si, ...filters } = params;
  return filters;
}

export function facetsRequest(inst: string, filters: JournalSearchParams): ApiRequest {
  return { path: `/${inst}/journals`, query: { ...filters, include_facets: true, limit: 1 } };
}

export function journalWorksRequest(
  inst: string,
  issnL: string,
  page: number,
  years?: YearParams,
): ApiRequest {
  return {
    path: `/${inst}/journals/${encodeURIComponent(issnL)}/works`,
    query: { page, page_size: 10, year_from: years?.year_from, year_to: years?.year_to },
  };
}

export function similarRequest(inst: string, issnL: string): ApiRequest {
  return { path: `/${inst}/journals/${encodeURIComponent(issnL)}/similar` };
}

export function neighboursRequest(inst: string, issnL: string): ApiRequest {
  return { path: `/${inst}/journals/${encodeURIComponent(issnL)}/neighbours` };
}

export function dealsRequest(inst: string, status: "current" | "archive" | "all"): ApiRequest {
  return { path: `/${inst}/deals`, query: { status } };
}

export function readDealsRequest(inst: string): ApiRequest {
  return { path: `/${inst}/deals/read` };
}

export function contractTextRequest(inst: string, dealId: number): ApiRequest {
  return { path: `/${inst}/deals/${dealId}/contract-text` };
}

export function contractTextIndexRequest(inst: string): ApiRequest {
  return { path: `/${inst}/deals/contract-text-index` };
}

export function limitationsRequest(inst: string): ApiRequest {
  return { path: `/${inst}/meta/limitations` };
}

export function bibliodiversityRequest(inst: string): ApiRequest {
  return { path: `/${inst}/bibliodiversity` };
}

export function freshnessRequest(inst: string): ApiRequest {
  return { path: `/${inst}/meta/freshness` };
}

export function institutionsRequest(): ApiRequest {
  return { path: "/institutions" };
}

export function funderDirectoryRequest(inst: string, params: FunderSearchParams): ApiRequest {
  return {
    path: `/${inst}/funders`,
    query: {
      q: params.q || undefined,
      country: params.country?.join("|"),
      policy_structured:
        params.policy_structured === undefined ? undefined : String(params.policy_structured),
      has_works: params.has_works === undefined ? undefined : String(params.has_works),
      oa_publishing: params.oa_publishing?.join("|"),
      green_archiving: params.green_archiving?.join("|"),
      data_policy: params.data_policy?.join("|"),
      sort: params.sort,
      dir: params.dir,
      offset: params.offset ?? 0,
      limit: params.limit ?? 50,
      year_from: params.year_from,
      year_to: params.year_to,
    },
  };
}

/** POST helper against the same-origin /api proxy. Never logs request bodies. */
export async function apiPost<T>(path: string, body: unknown): Promise<T> {
  try {
    const res = await fetch(`/api/v1${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
      signal: AbortSignal.timeout(30_000),
    });
    if (!res.ok) {
      console.error(`API ${res.status} on ${path}`);
      trackApiError("POST", path, res.status);
      throw new ApiError(res.status, path);
    }
    return (await res.json()) as T;
  } catch (err) {
    if (!(err instanceof ApiError))
      console.error(`Fetch failed on ${path}: ${err instanceof Error ? err.message : String(err)}`);
    throw err;
  }
}

/** Guided Journal Finder recommendation endpoint; manuscript text stays private. */
export async function recommendJournals(
  inst: string,
  req: RecommendRequest,
): Promise<RecommendResponse> {
  return apiPost<RecommendResponse>(`/${inst}/journals/recommend`, req);
}

export function authorsRequest(
  inst: string,
  q?: string,
  filters: AuthorSearchFilters = {},
  opts: AuthorFetchOptions = {},
): ApiRequest {
  return {
    path: `/${inst}/authors`,
    query: {
      q,
      limit: opts.limit,
      faculty: filters.faculty?.join("|"),
      org: filters.org?.join("|"),
      has_orcid: filters.has_orcid,
      works: filters.works?.join("|"),
      last_pub: filters.last_pub?.join("|"),
      topic: filters.topic?.join("|"),
      sort: opts.sort,
      offset: opts.offset,
      year_from: opts.year_from,
      year_to: opts.year_to,
    },
  };
}

export async function fetchAuthor(
  inst: string,
  pureUuid: string,
  years?: YearParams,
  signal?: AbortSignal,
): Promise<AuthorProfile> {
  return apiGet<AuthorProfile>(
    `/${inst}/authors/${encodeURIComponent(pureUuid)}`,
    {
      year_from: years?.year_from,
      year_to: years?.year_to,
    },
    signal,
  );
}

// --- Publishers + org units (browse facets) ---

export type OaTypeCounts = Partial<
  Record<"gold" | "diamond" | "generic" | "hybrid" | "subscription", number>
>;

export type PublisherListItem = Schemas["PublisherListItem"];

export type PublisherSearchResponse = Schemas["PublisherSearchResponse"];

export type DealDiscrepancy = Schemas["DealDiscrepancyRow"];

export type PublisherDetailResponse = Schemas["PublisherDetailResponse"];

export type PublisherSearchSort = "relevance" | "name" | "journals" | "works" | "deals" | "apc";

/** Part-kind filter on the publisher detail and gap-CSV endpoints; matches
 * the backend ?parts= values. */
export type PublisherPartsFilter = "chapter" | "part" | "standalone";

/** List params for the publisher surface; arrays are pipe-joined in the query. */
export type FunderSearchSort = "works" | "name";

export type FunderSearchParams = {
  q?: string;
  country?: string[];
  policy_structured?: boolean;
  has_works?: boolean;
  oa_publishing?: string[];
  green_archiving?: string[];
  data_policy?: string[];
  sort?: FunderSearchSort;
  dir?: "asc" | "desc";
  offset?: number;
  limit?: number;
  year_from?: number;
  year_to?: number;
};

export type PublisherSearchParams = {
  q?: string;
  oa_type?: string[];
  /** Canonical backend value; legacy "none" URLs are normalized client-side. */
  deal?: "covered" | "not_covered";
  topic?: string[];
  size?: string[];
  has_apc?: boolean;
  has_works?: boolean;
  sort?: PublisherSearchSort;
  dir?: "asc" | "desc";
  offset?: number;
  limit?: number;
  include_facets?: boolean;
  year_from?: number;
  year_to?: number;
};

/** Org-unit hierarchy level; institutes (MESA+, TechMed, DSI) are their
 * own level, separate from faculties and research groups. */
export type OrgUnitLevel = "faculty" | "group" | "institute";

export type OrgUnitItem = Schemas["OrgUnitItem"];

export type OrgUnitSearchResponse = Schemas["OrgUnitSearchResponse"];

export type OrgUnitDetailResponse = Schemas["OrgUnitDetailResponse"];

export type OrgUnitSearchSort = "relevance" | "name" | "authors" | "works" | "deal_works";

/** Top-authors card ordering on org-unit detail pages. */
export type OrgUnitAuthorSort = "share" | "works";

export type OrgUnitSearchParams = {
  level?: OrgUnitLevel;
  q?: string;
  faculty?: string[];
  /** Works strata on n_works: "1-4" | "5-19" | "20-49" | "50+". */
  works?: string[];
  uses_deals?: boolean;
  sort?: OrgUnitSearchSort;
  dir?: "asc" | "desc";
  offset?: number;
  limit?: number;
  include_facets?: boolean;
  year_from?: number;
  year_to?: number;
};

/** Unit names contain spaces, commas, "&" and "/": encode each segment,
 * keep "/" so the backend {name:path} route still resolves. */
export function encodeNamePath(name: string): string {
  return name.split("/").map(encodeURIComponent).join("/");
}

/** Usage filter dump for directory fetchers: paging keys stripped. */
export function usageDirectoryFilters(params: object): Record<string, unknown> | undefined {
  const {
    q: _q,
    sort: _sort,
    dir: _dir,
    offset: _offset,
    limit: _limit,
    include_facets: _include_facets,
    ...rest
  } = params as Record<string, unknown>;
  return Object.keys(rest).length ? rest : undefined;
}

export function publishersRequest(inst: string, params: PublisherSearchParams = {}): ApiRequest {
  return {
    path: `/${inst}/publishers`,
    query: {
      q: params.q,
      oa_type: params.oa_type?.join("|"),
      deal: params.deal,
      topic: params.topic?.join("|"),
      size: params.size?.join("|"),
      // String(false) must survive: false is a meaningful filter value.
      has_apc: params.has_apc === undefined ? undefined : String(params.has_apc),
      has_works: params.has_works === undefined ? undefined : String(params.has_works),
      sort: params.sort,
      dir: params.dir,
      offset: params.offset,
      limit: params.limit,
      include_facets: params.include_facets ? "true" : undefined,
      year_from: params.year_from,
      year_to: params.year_to,
    },
  };
}

export async function fetchPublisher(
  inst: string,
  name: string,
  years?: YearParams,
  parts?: PublisherPartsFilter,
  includeGaps: boolean = false,
  signal?: AbortSignal,
): Promise<PublisherDetailResponse> {
  return apiGet<PublisherDetailResponse>(
    `/${inst}/publishers/${encodeNamePath(name)}`,
    {
      year_from: years?.year_from,
      year_to: years?.year_to,
      parts,
      include_gaps: includeGaps ? undefined : "false",
    },
    signal,
  );
}

export async function fetchPublisherCrisGaps(
  inst: string,
  name: string,
  years?: YearParams,
  parts?: PublisherPartsFilter,
  signal?: AbortSignal,
): Promise<CrisGapsResponse> {
  return apiGet<CrisGapsResponse>(
    `/${inst}/publishers/${encodeNamePath(name)}/cris-gaps`,
    {
      year_from: years?.year_from,
      year_to: years?.year_to,
      parts,
    },
    signal,
  );
}

export function orgUnitsRequest(inst: string, params: OrgUnitSearchParams = {}): ApiRequest {
  return {
    path: `/${inst}/orgunits`,
    query: {
      level: params.level,
      q: params.q,
      faculty: params.faculty?.join("|"),
      works: params.works?.join("|"),
      uses_deals: params.uses_deals ? "true" : undefined,
      sort: params.sort,
      dir: params.dir,
      offset: params.offset,
      limit: params.limit,
      include_facets: params.include_facets ? "true" : undefined,
      year_from: params.year_from,
      year_to: params.year_to,
    },
  };
}

export async function fetchOrgUnit(
  inst: string,
  level: OrgUnitLevel,
  name: string,
  years?: YearParams,
  sort?: OrgUnitAuthorSort,
  includeGaps: boolean = false,
  signal?: AbortSignal,
): Promise<OrgUnitDetailResponse> {
  return apiGet<OrgUnitDetailResponse>(
    `/${inst}/orgunits/${level}/${encodeNamePath(name)}`,
    {
      year_from: years?.year_from,
      year_to: years?.year_to,
      sort,
      include_gaps: includeGaps ? undefined : "false",
    },
    signal,
  );
}

export async function fetchOrgUnitCrisGaps(
  inst: string,
  level: OrgUnitLevel,
  name: string,
  years?: YearParams,
  parts?: PublisherPartsFilter,
  signal?: AbortSignal,
): Promise<CrisGapsResponse> {
  return apiGet<CrisGapsResponse>(
    `/${inst}/orgunits/${level}/${encodeNamePath(name)}/cris-gaps`,
    {
      year_from: years?.year_from,
      year_to: years?.year_to,
      parts,
    },
    signal,
  );
}

export async function fetchJournalCrisGaps(
  inst: string,
  issnL: string,
  years?: YearParams,
  parts?: PublisherPartsFilter,
  signal?: AbortSignal,
): Promise<CrisGapsResponse> {
  return apiGet<CrisGapsResponse>(
    `/${inst}/journals/${encodeURIComponent(issnL)}/cris-gaps`,
    {
      year_from: years?.year_from,
      year_to: years?.year_to,
      parts,
    },
    signal,
  );
}

export async function fetchJournalCompliance(
  inst: string,
  issnL: string,
  funderId: number,
  signal?: AbortSignal,
): Promise<JournalComplianceResponse> {
  return apiGet<JournalComplianceResponse>(
    `/${inst}/journals/${encodeURIComponent(issnL)}/compliance`,
    { funder_id: funderId },
    signal,
  );
}

/** ISSN-Ls per batch request: the endpoint's cap. */
export const JOURNAL_BATCH_SIZE = 100;

/** Saved-journal lookup (shortlist). A longer list goes out in slices of
 * JOURNAL_BATCH_SIZE; the merged answer keeps the request order, and
 * `missing` names the ISSN-Ls outside the institution's browsable corpus. */
export async function fetchJournalBatch(
  inst: string,
  issnLs: string[],
  years?: YearParams,
  signal?: AbortSignal,
): Promise<JournalBatchResponse> {
  const slices: string[][] = [];
  for (let i = 0; i < issnLs.length; i += JOURNAL_BATCH_SIZE) {
    slices.push(issnLs.slice(i, i + JOURNAL_BATCH_SIZE));
  }
  const parts = await Promise.all(
    slices.map((slice) =>
      apiGet<JournalBatchResponse>(
        `/${inst}/journals/batch`,
        {
          issn_l: slice.join(","),
          year_from: years?.year_from,
          year_to: years?.year_to,
        },
        signal,
      ),
    ),
  );
  return {
    items: parts.flatMap((part) => part.items),
    missing: parts.flatMap((part) => part.missing),
  };
}

// --- Cited literature (what UT researchers cite) ---

export type CitedSummaryResponse = Schemas["CitedSummaryResponse"];
export type CitedPublishersResponse = Schemas["CitedPublishersResponse"];
export type CitedPublisherRow = Schemas["CitedPublisherRow"];
export type CitedPublisherDetail = Schemas["CitedPublisherDetail"];
export type CitedTrendResponse = Schemas["CitedTrendResponse"];
export type CitedOaTrendResponse = Schemas["CitedOaTrendResponse"];
export type CitedOaTrendPoint = Schemas["CitedOaTrendPoint"];
export type CitedOaTrendRow = Schemas["CitedOaTrendRow"];
export type CitedAgeResponse = Schemas["CitedAgeResponse"];
export type CitedJournalsResponse = Schemas["CitedJournalsResponse"];
export type CitedJournalRow = Schemas["CitedJournalRow"];
export type CitedWorksResponse = Schemas["CitedWorksResponse"];
export type CitedScenarioResponse = Schemas["CitedScenarioResponse"];
export type CitedAgreementsResponse = Schemas["CitedAgreementsResponse"];
export type CitedAgreementRow = Schemas["CitedAgreementRow"];
export type CitedUnitProfileResponse = Schemas["CitedUnitProfileResponse"];
export type CitedUnitProfileYear = Schemas["CitedUnitProfileYear"];
export type CitedUnitJournal = Schemas["CitedUnitJournal"];
export type CitedScenarioRow = Schemas["CitedScenarioRow"];
export type CitedWorkRow = Schemas["CitedWorkRow"];

/** Multi-select filters; the API splits each of them on "|". */
export const CITED_MULTI_KEYS = [
  "units",
  "kind",
  "ctype",
  "oa",
  "field",
  "lang",
  "stype",
  "wtype",
  "pub",
  "imprint",
  "src",
  "lic",
  "need",
] as const;
export type CitedMultiKey = (typeof CITED_MULTI_KEYS)[number];

export type CitedUnit = "references" | "cited" | "citing" | "authors";

/** Filters shared by every cited endpoint. */
export type CitedSearchParams = {
  /** Citing-work years or range, e.g. "2021" or "2021-2023". */
  cy?: string;
  level?: "faculty" | "group" | "institute";
  /** Cited-work publication years or range. */
  py?: string;
  /** Citation age in years or range. */
  age?: string;
  /** Cited works inside an applicable deal: yes or no. */
  deal?: "yes" | "no";
  /** Cited works with current read access: yes or no. */
  read?: "yes" | "no";
  /** Count citing years above the last complete year as given. */
  partial?: boolean;
  clean?: boolean;
  own?: "include" | "exclude";
} & Partial<Record<CitedMultiKey, string[]>>;

function citedParams(p: CitedSearchParams): ApiQuery {
  const out: ApiQuery = {
    cy: p.cy,
    level: p.level && p.level !== "faculty" ? p.level : undefined,
    py: p.py,
    age: p.age,
    deal: p.deal,
    read: p.read,
    partial: p.partial ? "true" : undefined,
    clean: p.clean === false ? "false" : undefined,
    own: p.own && p.own !== "include" ? p.own : undefined,
  };
  for (const key of CITED_MULTI_KEYS) {
    out[key] = p[key]?.join("|");
  }
  return out;
}

function citedSearch(p: CitedSearchParams): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(citedParams(p))) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  return search.toString();
}

/** Download URL for a cited CSV export (`name` ends in `.csv`); an <a
 * href> can point at it. The file counts in the page's unit, like the
 * table it sits under. */
export function citedCsvHref(
  inst: string,
  name: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  extra?: string,
): string {
  const qs = citedSearch(p);
  const parts = [qs, `unit=${encodeURIComponent(unit)}`];
  if (extra) parts.push(extra);
  return `/api/v1/${inst}/cited/${name}?${parts.filter(Boolean).join("&")}`;
}

export function citedSummaryRequest(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit = "references",
): ApiRequest {
  return { path: `/${inst}/cited`, query: { ...citedParams(p), unit } };
}

export function fetchCitedSummary(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  signal?: AbortSignal,
): Promise<CitedSummaryResponse> {
  return getRequest<CitedSummaryResponse>(citedSummaryRequest(inst, p, unit), signal);
}

export function citedPublishersRequest(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  page: {
    sort?: string;
    dir?: "asc" | "desc";
    offset?: number;
    limit?: number;
  } = {},
): ApiRequest {
  return {
    path: `/${inst}/cited/publishers`,
    query: { ...citedParams(p), unit, ...page },
  };
}

export function fetchCitedPublishers(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  page?: { sort?: string; dir?: "asc" | "desc"; offset?: number; limit?: number },
  signal?: AbortSignal,
): Promise<CitedPublishersResponse> {
  return getRequest<CitedPublishersResponse>(citedPublishersRequest(inst, p, unit, page), signal);
}

export function citedPublisherRequest(
  inst: string,
  p: CitedSearchParams,
  publisherId: string,
  unit: CitedUnit = "references",
): ApiRequest {
  return {
    path: `/${inst}/cited/publishers/${encodeURIComponent(publisherId)}`,
    query: { ...citedParams(p), unit },
  };
}

export function fetchCitedPublisher(
  inst: string,
  p: CitedSearchParams,
  publisherId: string,
  unit: CitedUnit,
  signal?: AbortSignal,
): Promise<CitedPublisherDetail> {
  return getRequest<CitedPublisherDetail>(
    citedPublisherRequest(inst, p, publisherId, unit),
    signal,
  );
}

export function citedTrendRequest(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  series = "top:5",
  measure = "references",
  smooth: 0 | 1 | 2 | 3 = 0,
  split?: string,
  other?: boolean,
): ApiRequest {
  return {
    path: `/${inst}/cited/trend`,
    query: {
      ...citedParams(p),
      unit,
      series,
      measure,
      smooth: smooth || undefined,
      // "none" is the API's id for the unknown publisher and must reach
      // the backend like any other split value.
      split: split || undefined,
      other: other ? 1 : undefined,
    },
  };
}

export function fetchCitedTrend(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  series?: string,
  measure?: string,
  smooth?: 0 | 1 | 2 | 3,
  split?: string,
  other?: boolean,
  signal?: AbortSignal,
): Promise<CitedTrendResponse> {
  return getRequest<CitedTrendResponse>(
    citedTrendRequest(inst, p, unit, series, measure, smooth, split, other),
    signal,
  );
}

export function citedOaTrendRequest(
  inst: string,
  p: CitedSearchParams,
  axis: "citing" | "published" = "citing",
  rows: string = "faculty",
): ApiRequest {
  return {
    path: `/${inst}/cited/oa-trend`,
    query: { ...citedParams(p), axis, rows },
  };
}

export function fetchCitedOaTrend(
  inst: string,
  p: CitedSearchParams,
  axis?: "citing" | "published",
  rows?: string,
  signal?: AbortSignal,
): Promise<CitedOaTrendResponse> {
  return getRequest<CitedOaTrendResponse>(citedOaTrendRequest(inst, p, axis, rows), signal);
}

export function citedAgeRequest(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  threshold = 10,
): ApiRequest {
  return {
    path: `/${inst}/cited/age`,
    query: { ...citedParams(p), unit, threshold: threshold === 10 ? undefined : threshold },
  };
}

export function fetchCitedAge(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  threshold?: number,
  signal?: AbortSignal,
): Promise<CitedAgeResponse> {
  return getRequest<CitedAgeResponse>(citedAgeRequest(inst, p, unit, threshold), signal);
}

export function citedJournalsRequest(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  page: {
    sort?: string;
    dir?: "asc" | "desc";
    offset?: number;
    limit?: number;
  } = {},
): ApiRequest {
  return {
    path: `/${inst}/cited/journals`,
    query: { ...citedParams(p), unit, ...page },
  };
}

export function fetchCitedJournals(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  page?: { sort?: string; dir?: "asc" | "desc"; offset?: number; limit?: number },
  signal?: AbortSignal,
): Promise<CitedJournalsResponse> {
  return getRequest<CitedJournalsResponse>(citedJournalsRequest(inst, p, unit, page), signal);
}

export function citedWorksRequest(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  page: {
    sort?: string;
    dir?: "asc" | "desc";
    offset?: number;
    limit?: number;
  } = {},
  fetched = true,
  q?: string,
): ApiRequest {
  const trimmedQ = q?.trim();
  return {
    path: `/${inst}/cited/works`,
    query: {
      ...citedParams(p),
      unit,
      ...page,
      fetched: fetched || undefined,
      q: trimmedQ || undefined,
    },
  };
}

export function fetchCitedWorks(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit,
  page?: { sort?: string; dir?: "asc" | "desc"; offset?: number; limit?: number },
  signal?: AbortSignal,
  fetched = true,
  q?: string,
): Promise<CitedWorksResponse> {
  return getRequest<CitedWorksResponse>(citedWorksRequest(inst, p, unit, page, fetched, q), signal);
}

export function citedScenarioRequest(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit = "references",
): ApiRequest {
  return {
    path: `/${inst}/cited/scenario`,
    query: { ...citedParams(p), unit },
  };
}

export function fetchCitedScenario(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit = "references",
  signal?: AbortSignal,
): Promise<CitedScenarioResponse> {
  return getRequest<CitedScenarioResponse>(citedScenarioRequest(inst, p, unit), signal);
}

export type CitedUnitProfileLevel = "faculty" | "group" | "institute";

export function citedAgreementsRequest(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit = "references",
  direction: "asc" | "desc" = "desc",
): ApiRequest {
  return {
    path: `/${inst}/cited/agreements`,
    query: { ...citedParams(p), unit, dir: direction },
  };
}

export function fetchCitedAgreements(
  inst: string,
  p: CitedSearchParams,
  unit: CitedUnit = "references",
  direction: "asc" | "desc" = "desc",
  signal?: AbortSignal,
): Promise<CitedAgreementsResponse> {
  return getRequest<CitedAgreementsResponse>(
    citedAgreementsRequest(inst, p, unit, direction),
    signal,
  );
}

export function citedUnitProfileRequest(
  inst: string,
  p: CitedSearchParams,
  level: CitedUnitProfileLevel,
  unit: string,
  pa?: string,
  pb?: string,
): ApiRequest {
  return {
    path: `/${inst}/cited/unit-profile`,
    query: { ...citedParams(p), level, unit, pa, pb },
  };
}

export function fetchCitedUnitProfile(
  inst: string,
  p: CitedSearchParams,
  level: CitedUnitProfileLevel,
  unit: string,
  pa?: string,
  pb?: string,
  signal?: AbortSignal,
): Promise<CitedUnitProfileResponse> {
  return getRequest<CitedUnitProfileResponse>(
    citedUnitProfileRequest(inst, p, level, unit, pa, pb),
    signal,
  );
}

// --- Cited citing works, coverage and co-citation ---

export type CitedCitingResponse = Schemas["CitedCitingResponse"];
export type CitedCitingRow = Schemas["CitedCitingRow"];
export type CitedCoverageResponse = Schemas["CitedCoverageResponse"];
export type CitedCoverageRow = Schemas["CitedCoverageRow"];
export type CitedDoiMatchResponse = Schemas["CitedDoiMatchResponse"];
export type CitedDoiMatchRow = Schemas["CitedDoiMatchRow"];
export type CitedExportTooLarge = Schemas["CitedExportTooLarge"];
export type CitedCocitationResponse = Schemas["CitedCocitationResponse"];
export type CitedCocitationRow = Schemas["CitedCocitationRow"];
export type CitedCocitationFocus = Schemas["CitedCocitationFocus"];
export type CitedCocitationEmbeddingRow = Schemas["CitedCocitationEmbeddingRow"];
export type CitedCocitationOverlap = Schemas["CitedCocitationOverlap"];
export type CitedCocitationSearchResponse = Schemas["CitedCocitationSearchResponse"];
export type CitedCocitationSearchRow = Schemas["CitedCocitationSearchRow"];

/** Query-string values of the shared cited filters, without the `unit`
 * key: the citing, coverage, references and cocitation endpoints take no
 * counting unit. */
export function citedReferencesQuery(p: CitedSearchParams): string {
  const { unit: _unit, ...rest } = citedParams(p);
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(rest)) {
    if (value === undefined || value === null || value === "") continue;
    search.set(key, String(value));
  }
  return search.toString();
}

/** The request of one references export. Only the workbook route takes a
 * DOI list; the CSV always holds every reference of the filters. */
export function citedReferencesExport(
  inst: string,
  kind: "excel" | "csv",
  query: string,
  dois: string[],
): { path: string; query: string; body?: { dois: string[] } } {
  return {
    path: `/${inst}/cited/references.${kind === "excel" ? "xlsx" : "csv"}`,
    query,
    body: kind === "excel" && dois.length > 0 ? { dois } : undefined,
  };
}

/** Download URL for the references CSV of the current filters. */
export function citedReferencesCsvHref(inst: string, p: CitedSearchParams): string {
  const qs = citedReferencesQuery(p);
  return `/api/v1/${inst}/cited/references.csv?${qs}`;
}

/** Download URL for the co-citation pair matrix (`top` caps the paired
 * sources; the endpoint's own default applies without it). */
export function citedCocitationCsvHref(inst: string, p: CitedSearchParams, top?: number): string {
  const search = new URLSearchParams(citedReferencesQuery(p));
  if (top !== undefined) search.set("top", String(top));
  return `/api/v1/${inst}/cited/cocitation.csv?${search.toString()}`;
}

export function citedCitingRequest(
  inst: string,
  p: CitedSearchParams,
  page: {
    sort?: string;
    dir?: "asc" | "desc";
    offset?: number;
    limit?: number;
  } = {},
  q?: string,
): ApiRequest {
  const trimmedQ = q?.trim();
  return {
    path: `/${inst}/cited/citing`,
    query: { ...citedParams(p), ...page, q: trimmedQ || undefined },
  };
}

export function fetchCitedCiting(
  inst: string,
  p: CitedSearchParams,
  page?: { sort?: string; dir?: "asc" | "desc"; offset?: number; limit?: number },
  q?: string,
  signal?: AbortSignal,
): Promise<CitedCitingResponse> {
  return getRequest<CitedCitingResponse>(citedCitingRequest(inst, p, page, q), signal);
}

export function citedCoverageRequest(inst: string, p: CitedSearchParams): ApiRequest {
  return { path: `/${inst}/cited/coverage`, query: citedParams(p) };
}

export function fetchCitedCoverage(
  inst: string,
  p: CitedSearchParams,
  signal?: AbortSignal,
): Promise<CitedCoverageResponse> {
  return getRequest<CitedCoverageResponse>(citedCoverageRequest(inst, p), signal);
}

export type CitedCitingJournalsResponse = Schemas["CitedCitingJournalsResponse"];
export type CitedCitingJournalRow = Schemas["CitedCitingJournalRow"];

export function citedCitingJournalsRequest(inst: string, p: CitedSearchParams): ApiRequest {
  return { path: `/${inst}/cited/citing-journals`, query: citedParams(p) };
}

export function fetchCitedCitingJournals(
  inst: string,
  p: CitedSearchParams,
  signal?: AbortSignal,
): Promise<CitedCitingJournalsResponse> {
  return getRequest<CitedCitingJournalsResponse>(citedCitingJournalsRequest(inst, p), signal);
}

/** Download URL for the citing-journals table of the current filters. */
export function citedCitingJournalsCsvHref(inst: string, p: CitedSearchParams): string {
  const search = new URLSearchParams(citedReferencesQuery(p));
  return `/api/v1/${inst}/cited/citing-journals.csv?${search.toString()}`;
}

export function citedCocitationRequest(
  inst: string,
  p: CitedSearchParams,
  focus: string,
  measure?: string,
  limit?: number,
): ApiRequest {
  return {
    path: `/${inst}/cited/cocitation`,
    query: {
      ...citedParams(p),
      focus,
      measure: measure || undefined,
      limit,
    },
  };
}

export function fetchCitedCocitation(
  inst: string,
  p: CitedSearchParams,
  focus: string,
  measure?: string,
  limit?: number,
  signal?: AbortSignal,
): Promise<CitedCocitationResponse> {
  return getRequest<CitedCocitationResponse>(
    citedCocitationRequest(inst, p, focus, measure, limit),
    signal,
  );
}

export function citedCocitationSearchRequest(
  inst: string,
  p: CitedSearchParams,
  q: string,
): ApiRequest {
  return { path: `/${inst}/cited/cocitation/search`, query: { ...citedParams(p), q } };
}

export function fetchCitedCocitationSearch(
  inst: string,
  p: CitedSearchParams,
  q: string,
  signal?: AbortSignal,
): Promise<CitedCocitationSearchResponse> {
  return getRequest<CitedCocitationSearchResponse>(
    citedCocitationSearchRequest(inst, p, q),
    signal,
  );
}

/** Per-DOI status for the paste box. */
export async function matchCitedDois(
  inst: string,
  p: CitedSearchParams,
  dois: string[],
): Promise<CitedDoiMatchResponse> {
  const qs = citedReferencesQuery(p);
  const path = qs ? `/${inst}/cited/citing/match?${qs}` : `/${inst}/cited/citing/match`;
  return apiPost<CitedDoiMatchResponse>(path, { dois });
}

/** Filename out of a Content-Disposition header; the RFC 5987 form wins. */
function filenameFromDisposition(header: string | null): string | null {
  if (!header) return null;
  const utf8 = /filename\*=(?:UTF-8|utf-8)''([^;]+)/.exec(header);
  if (utf8) {
    try {
      return decodeURIComponent(utf8[1].trim().replace(/^"|"$/g, ""));
    } catch {
      return utf8[1].trim().replace(/^"|"$/g, "");
    }
  }
  const plain = /filename="?([^";]+)"?/.exec(header);
  return plain ? plain[1].trim() : null;
}

/**
 * Fetch one of the streaming exports (CSV, XLSX) as a file download,
 * carrying the query string in the URL and, for the DOI-restricted XLSX,
 * the DOI list in a POST body. Big exports take up to a minute or two, so
 * there is no short timeout; the caller owns the busy state.
 */
export async function downloadCitedFile(
  path: string,
  query?: string,
  body?: unknown,
): Promise<void> {
  const search = query ? `?${query}` : "";
  const res = await fetch(`/api/v1${path}${search}`, {
    method: body !== undefined ? "POST" : "GET",
    headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  if (!res.ok) {
    console.error(`API ${res.status} on ${path}`);
    trackApiError(body !== undefined ? "POST" : "GET", path, res.status);
    throw await downloadError(res, path);
  }
  const blob = await res.blob();
  const name = filenameFromDisposition(res.headers.get("Content-Disposition"));
  const url = URL.createObjectURL(blob);
  try {
    const a = document.createElement("a");
    a.href = url;
    if (name) a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
  } finally {
    URL.revokeObjectURL(url);
  }
}

/** The error for a refused download. A 413 from the references exports
 * carries the counts the download section words its message with; any other
 * failure stays the plain status error. */
async function downloadError(res: Response, path: string): Promise<ApiError> {
  const error = new ApiError(res.status, path);
  if (res.status === 413) {
    try {
      const { count, limit } = (await res.json()).detail as Partial<CitedExportTooLarge>;
      if (typeof count === "number" && typeof limit === "number") error.tooLarge = { count, limit };
    } catch {
      // The body is not the API's JSON: the status alone names the failure.
    }
  }
  return error;
}
