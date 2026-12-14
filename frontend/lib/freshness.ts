import type { components } from "@/lib/api-types";

export type SourceFreshness = components["schemas"]["SourceFreshness"];
export type FreshnessSchedule = components["schemas"]["FreshnessSchedule"];
export type FreshnessStatus = components["schemas"]["FreshnessStatus"];

type SourceInfo = { name: string; harvest: string | null; url: string };

/** What each `source` of /meta/freshness stands for: the name shown in the
 * tables, the `harvest_runs.source` that carries it, and the site where that
 * harvest reads. Mirrors SOURCES in
 * backend/src/journal_browser/services/freshness.py; add a row here when a
 * source is added there. An empty url means the source has no public site
 * (the Pure link is the institution's own portal, the author records are
 * built on this server). */
export const SOURCE_INFO: Record<string, SourceInfo> = {
  pure: { name: "Pure", harvest: "pure", url: "" },
  "openalex-stats": {
    name: "OpenAlex publication counts",
    harvest: "openalex",
    url: "https://openalex.org",
  },
  "openalex-works": {
    name: "OpenAlex publications",
    harvest: "openalex",
    url: "https://openalex.org",
  },
  crossref: { name: "Crossref", harvest: "crossref", url: "https://www.crossref.org" },
  openaire: { name: "OpenAIRE", harvest: "openaire", url: "https://openaire.eu" },
  orcid: { name: "ORCID", harvest: "orcid", url: "https://orcid.org" },
  "openalex-authors": {
    name: "OpenAlex authors",
    harvest: "openalex",
    url: "https://openalex.org",
  },
  authors: { name: "Author records", harvest: "local", url: "" },
  "openalex-journals": {
    name: "OpenAlex journals",
    harvest: "openalex",
    url: "https://openalex.org",
  },
  "openalex-oa": {
    name: "OpenAlex open access status",
    harvest: "openalex",
    url: "https://openalex.org",
  },
  "openalex-cited-works": {
    name: "OpenAlex cited works",
    harvest: "openalex",
    url: "https://openalex.org",
  },
  "openalex-funders": {
    name: "OpenAlex funders",
    harvest: "openalex",
    url: "https://openalex.org",
  },
  "openaccess-nl": {
    name: "openaccess.nl",
    harvest: "openaccess.nl",
    url: "https://www.openaccess.nl/en/publishing/publisher-deals",
  },
  jct: {
    name: "Journal Checker Tool (JCT)",
    harvest: "jct",
    url: "https://journalcheckertool.org/transformative-agreements/",
  },
  oaforward: {
    name: "OA Forward agreement registry",
    harvest: "oaforward",
    url: "https://oaforward.org/portfolio/registry-of-open-publishing-agreements/",
  },
  openapc: { name: "OpenAPC", harvest: "openapc", url: "https://github.com/OpenAPC/openapc-de" },
  doaj: { name: "DOAJ", harvest: "doaj", url: "https://doaj.org" },
  // The weekly landing of raw records; only the admin card lists it.
  "jisc-opf": {
    name: "Jisc Open Policy Finder records",
    harvest: "jisc_opf",
    url: "https://openpolicyfinder.jisc.ac.uk",
  },
  "jisc-policies": {
    name: "Jisc Open Policy Finder",
    harvest: "jisc_opf",
    url: "https://openpolicyfinder.jisc.ac.uk",
  },
  scimago: { name: "Scimago", harvest: "scimagojr", url: "https://www.scimagojr.com" },
  ror: { name: "ROR", harvest: null, url: "https://ror.org" },
  "publisher-ror": {
    name: "ROR publisher links",
    harvest: "ror_publisher",
    url: "https://ror.org",
  },
  datacite: { name: "DataCite", harvest: "datacite", url: "https://datacite.org" },
  arxiv: { name: "arXiv", harvest: "arxiv", url: "https://arxiv.org" },
  rxiv: { name: "bioRxiv and medRxiv", harvest: "rxiv", url: "https://www.biorxiv.org" },
  zenodo: { name: "Zenodo", harvest: "zenodo", url: "https://zenodo.org" },
  scholix: { name: "ScholeXplorer", harvest: "scholix", url: "https://scholexplorer.openaire.eu" },
  "openalex-awards": { name: "OpenAlex awards", harvest: "openalex", url: "https://openalex.org" },
  opencitations: {
    name: "OpenCitations",
    harvest: "opencitations",
    url: "https://opencitations.net",
  },
  "crossref-retractions": {
    name: "Crossref retractions",
    harvest: "crossref",
    url: "https://www.crossref.org",
  },
  europepmc: { name: "Europe PMC", harvest: "europepmc", url: "https://europepmc.org" },
  "ecb-rates": { name: "ECB exchange rates", harvest: "ecb", url: "https://www.ecb.europa.eu" },
  wikidata: { name: "Wikidata", harvest: "wikidata", url: "https://www.wikidata.org" },
  "crossref-journals": {
    name: "Crossref journal coverage",
    harvest: "crossref_journals",
    url: "https://www.crossref.org",
  },
  "issn-ltwa": { name: "ISSN LTWA", harvest: "issn_ltwa", url: "https://www.issn.org" },
  "issn-portal": { name: "ISSN Portal", harvest: "issn_portal", url: "https://portal.issn.org" },
  "ai-policies": { name: "AI and TDM policies", harvest: "aipolicy", url: "" },
  preservation: { name: "Preservation", harvest: "preservation", url: "" },
  "publisher-host-types": {
    name: "Publisher host types",
    harvest: "publisher_host_types",
    url: "",
  },
  "org-edges": { name: "Organisation parent edges", harvest: "org_edges", url: "" },
  "journal-embeddings": { name: "Journal embeddings", harvest: "journal_embeddings", url: "" },
  // Derivations from stored data; only the admin card lists them.
  "openalex-publishers": {
    name: "OpenAlex publisher lineage",
    harvest: "openalex",
    url: "https://openalex.org",
  },
  "hijacked-journals": {
    name: "Hijacked Journal Checker",
    harvest: "hijacked-journals",
    url: "https://retractionwatch.com/the-retraction-watch-hijacked-journal-checker/",
  },
  "doaj-withdrawals": {
    name: "DOAJ withdrawn journals",
    harvest: "doaj-withdrawals",
    url: "https://doaj.org",
  },
  "journal-integrity": { name: "Journal integrity signals", harvest: "journal_integrity", url: "" },
  "venue-fusion": { name: "Venue fusion", harvest: "venue_fusion", url: "" },
  "deal-issn-l": { name: "Deal ISSN-L backfill", harvest: "issn_backfill", url: "" },
  "openalex-funder-records": {
    name: "OpenAlex funders",
    harvest: "openalex",
    url: "https://openalex.org",
  },
  "openaire-funders": { name: "OpenAIRE funders", harvest: "openaire", url: "https://openaire.eu" },
  "funder-aliases": { name: "Funder aliases", harvest: "local", url: "" },
  "funder-ror-map": { name: "Funder ROR map", harvest: "ror", url: "https://ror.org" },
  "pure-authors": { name: "Pure author lists", harvest: "pure", url: "" },
  "work-partners": { name: "Partner institutions per work", harvest: "work_partners", url: "" },
};

/** Name and link for a freshness row. A source this frontend does not know
 * (the backend added one) is shown under its key. */
export function sourceInfo(source: string): SourceInfo {
  return SOURCE_INFO[source] ?? { name: source, harvest: null, url: "" };
}

/** The site a harvest run of one `harvest_runs.source` reads; "" when there
 * is no site to link to. */
export function harvestUrl(source: string): string {
  return Object.values(SOURCE_INFO).find((info) => info.harvest === source)?.url ?? "";
}

const DAY_MS = 86_400_000;

/** Calendar days between a date and `now`: 0 for today, 1 for yesterday. The
 * time of day is ignored, so 23 hours ago can be a day. */
export function daysAgo(iso: string, now: Date): number {
  const then = new Date(iso);
  then.setHours(0, 0, 0, 0);
  const today = new Date(now);
  today.setHours(0, 0, 0, 0);
  return Math.max(0, Math.round((today.getTime() - then.getTime()) / DAY_MS));
}

const STATUS_RANK: Record<FreshnessStatus, number> = { failed: 0, overdue: 1, ok: 2 };

/** The rows that need attention: the sources whose last refresh failed or
 * that are overdue, the failed ones first. */
export function staleSources(rows: SourceFreshness[]): SourceFreshness[] {
  return rows
    .filter((row) => row.status !== "ok")
    .sort((a, b) => STATUS_RANK[a.status] - STATUS_RANK[b.status]);
}
