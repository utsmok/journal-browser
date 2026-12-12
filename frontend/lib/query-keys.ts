import type {
  AuthorFetchOptions,
  AuthorSearchFilters,
  CollaborationSearchParams,
  CitedSearchParams,
  CitedUnit,
  FunderSearchParams,
  JournalSearchParams,
  OrgUnitAuthorSort,
  OrgUnitLevel,
  OrgUnitSearchParams,
  PublisherSearchParams,
  YearParams,
} from "@/lib/api";

/**
 * TanStack Query key factory: one place owns every cache key shape.
 * Every key leads with the institution code — two hosted universities
 * must never share cache entries.
 *
 * Detail keys end with the scope a visitor can change in the browser
 * (funder, year range, author sort). Those parts default to null, which is
 * the unscoped document: the server fetches it and seeds the cache under the
 * same key (see SeededQuery), so the page renders on the server and the
 * browser does not fetch it again.
 */
export const qk = {
  journals: (i: string, params: JournalSearchParams) => ["journals", i, params] as const,
  /** The result list: full-text and semantic searches never share an entry. */
  journalsSearch: (i: string, params: JournalSearchParams, semantic: boolean) =>
    ["journals", i, params, semantic ? "semantic" : "fts"] as const,
  facets: (i: string, filters: JournalSearchParams) => ["facets", i, filters] as const,
  journal: (
    i: string,
    issnL: string,
    funderId: number | null = null,
    yearFrom: number | null = null,
    yearTo: number | null = null,
  ) => ["journal", i, issnL, funderId, yearFrom, yearTo] as const,
  journalBatch: (i: string, issnLs: string[], years: YearParams) =>
    ["journal-batch", i, issnLs, years.year_from ?? null, years.year_to ?? null] as const,
  journalGaps: (i: string, issnL: string) => ["journal-gaps", i, issnL] as const,
  similar: (i: string, issnL: string) => ["similar", i, issnL] as const,
  neighbours: (i: string, issnL: string) => ["neighbours", i, issnL] as const,
  works: (
    i: string,
    issnL: string,
    page: number,
    yearFrom: number | null = null,
    yearTo: number | null = null,
  ) => ["works", i, issnL, page, yearFrom, yearTo] as const,
  deals: (i: string, status: "current" | "archive" | "all") => ["deals", i, status] as const,
  readDeals: (i: string) => ["read-deals", i] as const,
  contractTextIndex: (i: string) => ["contract-text-index", i] as const,
  limitations: (i: string) => ["limitations", i] as const,
  bibliodiversity: (i: string) => ["bibliodiversity", i] as const,
  freshness: (i: string) => ["freshness", i] as const,
  institutions: () => ["institutions"] as const,
  publishers: (i: string, params: PublisherSearchParams) => ["publishers", i, params] as const,
  publisher: (
    i: string,
    name: string,
    yearFrom: number | null = null,
    yearTo: number | null = null,
  ) => ["publisher", i, name, yearFrom, yearTo] as const,
  publisherGaps: (i: string, name: string) => ["publisher-gaps", i, name] as const,
  orgunits: (i: string, params: OrgUnitSearchParams) => ["orgunits", i, params] as const,
  orgunit: (
    i: string,
    level: OrgUnitLevel,
    name: string,
    yearFrom: number | null = null,
    yearTo: number | null = null,
    sort: OrgUnitAuthorSort = "share",
  ) => ["orgunit", i, level, name, yearFrom, yearTo, sort] as const,
  orgunitGaps: (i: string, level: OrgUnitLevel, name: string) =>
    ["orgunit-gaps", i, level, name] as const,
  funders: (i: string, q: string) => ["funders", i, q] as const,
  funderDirectory: (i: string, params: FunderSearchParams) =>
    ["funders", i, params.q ?? "", params] as const,
  authors: (i: string, q: string | null, filters: AuthorSearchFilters, opts: AuthorFetchOptions) =>
    ["authors", i, q, filters, opts] as const,
  funder: (i: string, id: number, yearFrom: number | null = null, yearTo: number | null = null) =>
    ["funder", i, id, yearFrom, yearTo] as const,
  author: (
    i: string,
    authorId: string,
    yearFrom: number | null = null,
    yearTo: number | null = null,
  ) => ["author", i, authorId, yearFrom, yearTo] as const,
  collaborations: (i: string, p: CollaborationSearchParams, offset: number) =>
    ["collaborations", i, p, offset] as const,
  collaborationMap: (i: string, p: CollaborationSearchParams) =>
    ["collaboration-map", i, p] as const,
  collaboration: (i: string, ror: string, p: CollaborationSearchParams) =>
    ["collaboration", i, ror, p] as const,
  collaborationWorks: (i: string, ror: string, p: CollaborationSearchParams, offset: number) =>
    ["collaboration-works", i, ror, p, offset] as const,
  citedSummary: (i: string, p: CitedSearchParams, unit: CitedUnit) =>
    ["cited-summary", i, p, unit] as const,
  citedPublishers: (
    i: string,
    p: CitedSearchParams,
    unit: CitedUnit,
    page: { sort?: string; dir?: "asc" | "desc"; offset?: number; limit?: number } = {},
  ) => ["cited-publishers", i, p, unit, page] as const,
  citedPublisher: (i: string, p: CitedSearchParams, publisherId: string, unit: CitedUnit) =>
    ["cited-publisher", i, p, publisherId, unit] as const,
  citedTrend: (
    i: string,
    p: CitedSearchParams,
    unit: CitedUnit,
    series: string,
    measure: string,
    smooth: number,
    split?: string,
    other?: boolean,
  ) => ["cited-trend", i, p, unit, series, measure, smooth, split ?? null, other ?? false] as const,
  citedOaTrend: (i: string, p: CitedSearchParams, axis: string, rows: string) =>
    ["cited-oa-trend", i, p, axis, rows] as const,
  citedAge: (i: string, p: CitedSearchParams, unit: CitedUnit, threshold: number) =>
    ["cited-age", i, p, unit, threshold] as const,
  citedJournals: (
    i: string,
    p: CitedSearchParams,
    unit: CitedUnit,
    page: { sort?: string; dir?: "asc" | "desc"; offset?: number; limit?: number } = {},
  ) => ["cited-journals", i, p, unit, page] as const,
  citedWorks: (
    i: string,
    p: CitedSearchParams,
    unit: CitedUnit,
    page: { sort?: string; dir?: "asc" | "desc"; offset?: number; limit?: number } = {},
    fetched = true,
    q?: string,
  ) => ["cited-works", i, p, unit, page, fetched, q?.trim() || ""] as const,
  citedScenario: (i: string, p: CitedSearchParams, unit: CitedUnit) =>
    ["cited-scenario", i, p, unit] as const,
  citedAgreements: (i: string, p: CitedSearchParams, unit: CitedUnit, dir: "asc" | "desc") =>
    ["cited-agreements", i, p, unit, dir] as const,
  citedUnitProfile: (
    i: string,
    p: CitedSearchParams,
    level: string,
    unit: string,
    pa?: string,
    pb?: string,
  ) => ["cited-unit-profile", i, p, level, unit, pa, pb] as const,
  citedCiting: (
    i: string,
    p: CitedSearchParams,
    page: { sort?: string; dir?: "asc" | "desc"; offset?: number; limit?: number } = {},
    q?: string,
  ) => ["cited-citing", i, p, page, q?.trim() || ""] as const,
  citedCoverage: (i: string, p: CitedSearchParams) => ["cited-coverage", i, p] as const,
  citedCitingJournals: (i: string, p: CitedSearchParams) =>
    ["cited-citing-journals", i, p] as const,
  citedCocitation: (i: string, p: CitedSearchParams, focus: string, measure?: string) =>
    ["cited-cocitation", i, p, focus, measure ?? null] as const,
  citedCocitationSearch: (i: string, p: CitedSearchParams, q: string) =>
    ["cited-cocitation-search", i, p, q] as const,
  /** Docs reference (markdown served by the backend; the documents are
   * global, the institution code only scopes the cache slot). */
  docs: (i: string) => ["docs", i] as const,
  doc: (i: string, slug: string) => ["docs", i, slug] as const,
};
