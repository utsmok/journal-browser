/** Vocabulary and topics response types. The routers return plain
 * dicts, so these mirror the service shapes in
 * backend/src/journal_browser/services/mapper/{vocabulary,grounding,
 * termchecks,topics}.py; the generated-schema endpoints (options
 * status, SapBERT synonyms) alias lib/api-types.ts. */

import type { components } from "@/lib/api-types";

type Schemas = components["schemas"];

export type PhraseRow = {
  text: string;
  score: number;
  relevance: number;
  /** Core papers containing the phrase (title/abstract). */
  df_core: number;
  /** Present only when the background sample is built; the rank
   * follows log_ratio then. */
  df_background?: number;
  g2?: number;
  log_ratio?: number | null;
  flagged?: boolean;
};
export type AbbreviationRow = { short: string; long: string; sentence: string };
export type PhrasesOut = {
  phrases: PhraseRow[];
  abbreviations: AbbreviationRow[];
  n_texts: number;
};

export type GroundMatch = {
  source: string;
  scheme: string;
  name: string;
  evidence: string;
  id?: string;
  works_count?: number;
  detail?: string | null;
};

export type GroundTerm = {
  term: string;
  matches: GroundMatch[];
  similar: { text: string; cosine: number }[];
  unavailable: { source: string; reason: string }[];
};

export type GroundOut = { terms: GroundTerm[] };

export type BackgroundStatus = {
  n: number | null;
  seed: number | null;
  built_at: string | null;
} | null;

export type KeynessRow = {
  term: string;
  df_core: number;
  df_background: number;
  g2: number;
  log_ratio: number | null;
  flagged: boolean;
};

export type KeynessOut = {
  computed_at: string;
  n_core: number;
  n_background: number;
  g2_threshold: number;
  results: KeynessRow[];
};

export type CheckRow = {
  term: string;
  concept: string;
  stem_drift: { search: number; exact: number; ratio: number | null; flagged: boolean };
  under_match: { bare: number; quoted_plural: number; suggestion: string; flagged: boolean };
  topic_drift: {
    own_similarity: number | null;
    other_similarity: number | null;
    other_concept: string | null;
    flagged: boolean;
  };
  unique_yield: { hits: number; unique: number; flagged: boolean };
  core_coverage: { hits: number; core_found: number; openalex_ids: string[] };
};

export type ChecksOut = { checked_at: string; results: CheckRow[] };

export type MissingGroup = { label: string; terms: string[]; covered_by: string | null };
export type MissingOut = { groups: MissingGroup[]; uncovered: number; n_texts: number };

/** One priced OpenAlex search for a candidate term (probe search). */
export type ProbeOut = {
  term: string;
  hits: number;
  core_found: number;
  n_core: number;
};

/** Readable names for the scheme ids the flattened topic rows carry
 * ({scheme, id, name, ...}); unknown ids display as stored. */
export const TOPIC_SCHEME_LABELS: Record<string, string> = {
  "openalex-topic": "OpenAlex topic",
  "openalex-concept": "OpenAlex concept",
  fos: "Fields of Science",
  sdg: "SDG",
  mesh: "MeSH",
  asjc: "Scopus subject",
};

export type TopicChip = {
  scheme: string;
  name: string;
  group_method?: string;
  score?: number;
  major?: boolean;
  trust?: number;
};

export type SideBySideOut = { work_id: number; groups: { members: TopicChip[] }[] };

export type CrosswalkPair = {
  scheme_a: string;
  term_a: string;
  scheme_b: string;
  term_b: string;
  p_b_given_a: number;
  pmi: number;
  jaccard: number;
  support: number;
};

/** A cross-scheme label match by embedding similarity (method
 * `embedding`); never query evidence. */
export type EmbeddingPair = {
  scheme_a: string;
  term_a: string;
  scheme_b: string;
  term_b: string;
  cosine: number;
};

export type CrosswalkValidation = {
  works: number;
  works_fit: number;
  pairs_fit: number;
  pairs_holdout: number;
  pairs_common: number;
  spearman: number | null;
};

export type CrosswalkOut = {
  links: number;
  pairs: CrosswalkPair[];
  validation?: CrosswalkValidation;
  embedding?: { links: number; pairs: EmbeddingPair[] };
};

/** A consensus topic group: labels tied together by exact, published
 * or co-assignment links; usable as a map axis row. */
export type ConsensusGroup = {
  label: string;
  terms: string[];
  sources: string[];
  support: number;
  methods: string[];
};
export type ConsensusOut = { groups: ConsensusGroup[] };

export type OptionsStatus = Schemas["OptionsStatusOut"];
export type SapbertOut = Schemas["SynonymsOut"];

/** How each match was found, per the DESIGN evidence ladder. */
export const EVIDENCE_LABELS: Record<string, string> = {
  "mesh-descriptor": "MeSH descriptor",
  "mesh-entry-term": "MeSH entry term",
  "ols-label": "OLS label",
  "ols-synonym": "OLS exact synonym",
  "openalex-keyword": "OpenAlex keyword",
  "openalex-text": "OpenAlex aboutness",
  "pubmed-mapping": "PubMed term mapping",
  pubtator: "PubTator entity",
  embedding: "Embedding neighbour",
  sapbert: "SapBERT",
};

/** Evidence types that carry the synonym label (DESIGN evidence
 * ladder); embedding neighbours never do. They are similar terms only. */
const SYNONYM_EVIDENCE: Record<string, true> = {
  "mesh-entry-term": true,
  "ols-synonym": true,
  "openalex-keyword": true,
  "pubmed-mapping": true,
};

export function isSynonymEvidence(evidence: string): boolean {
  return SYNONYM_EVIDENCE[evidence] === true;
}

export function evidenceLabel(evidence: string): string {
  return EVIDENCE_LABELS[evidence] ?? evidence;
}
