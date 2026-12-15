/** Export the compiled query string to other database dialects through
@iebh/polyglot. The backend's `query_string` (word-operator boolean
syntax) is the input; polyglot parses and recompiles it per engine. */

import polyglot from "@iebh/polyglot";

export type ExportRow = { id: string; label: string; query: string };

export const EXPORT_ENGINES: { id: string; label: string }[] = [
  { id: "PubMed full", label: "PubMed" },
  // "Scopus (advanced search)" emits a bare NOT, which Scopus's query
  // language rejects; the basic-search engine emits the valid AND NOT.
  { id: "Scopus (basic search)", label: "Scopus" },
  { id: "Web of Science", label: "Web of Science" },
  { id: "Ovid MEDLINE", label: "Ovid MEDLINE" },
];

export function exportQueries(queryString: string): ExportRow[] {
  const input = queryString.trim();
  if (!input) return [];
  const all = polyglot.translateAll(input);
  return EXPORT_ENGINES.map(({ id, label }) => ({
    id,
    label,
    query: (all[id] ?? "").trim(),
  }));
}
