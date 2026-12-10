export type SourceRow = {
  id: string;
  name: string;
};

// The provides / transport / usedBy prose for each source lives in
// frontend/messages/en/dataPipeline.json under
// sources.<id>Provides / <id>Transport / <id>UsedBy.
export const SOURCES: SourceRow[] = [
  { id: "openalex", name: "OpenAlex" },
  { id: "crossref", name: "Crossref" },
  { id: "datacite", name: "DataCite" },
  { id: "zenodo", name: "Zenodo" },
  { id: "arxiv", name: "arXiv" },
  { id: "rxiv", name: "bioRxiv and medRxiv" },
  { id: "scholexplorer", name: "Scholexplorer" },
  { id: "openaire", name: "OpenAIRE Graph API" },
  { id: "orcid", name: "ORCID" },
  { id: "pureOai", name: "Pure OAI-PMH" },
  { id: "openaccessNl", name: "openaccess.nl" },
  { id: "jct", name: "JCT (cOAlition S)" },
  { id: "oaforward", name: "OA Forward registry" },
  { id: "openapc", name: "OpenAPC" },
  { id: "doaj", name: "DOAJ" },
  { id: "wikidata", name: "Wikidata" },
  { id: "crossrefJournals", name: "Crossref journals" },
  { id: "issnLtwa", name: "ISSN LTWA" },
  { id: "issnPortal", name: "ISSN Portal" },
  { id: "ror", name: "ROR" },
  { id: "opencitations", name: "OpenCitations" },
  { id: "scimago", name: "Scimago Journal Rank" },
  { id: "jisc", name: "Jisc Open Policy Finder" },
  { id: "dbip", name: "DB-IP Country Lite" },
  { id: "europepmc", name: "Europe PMC" },
  { id: "purePortal", name: "Pure research portal" },
  { id: "orgEdges", name: "Curated org edges" },
  { id: "ecb", name: "ECB exchange rates" },
  { id: "utMetadata", name: "institutional metadata platform" },
  { id: "embeddings", name: "BAAI/bge-small-en-v1.5" },
];
