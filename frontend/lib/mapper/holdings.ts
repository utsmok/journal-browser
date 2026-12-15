/**
 * Per-seed source holdings and edge confidence phrasing.
 *
 * A full-tier seed lookup fuses four record sources; Europe PMC joins
 * when the project asks for it. A seed missing from a source shows the
 * gap (design: "Each seed shows whether every source holds it"), and a
 * seed missing from OpenAlex is labelled and stays out of OpenAlex-only
 * checks (the expansion steps already guard on the id).
 */

export const FUSION_SOURCES = ["openalex", "crossref", "openaire", "datacite"] as const;

/** Sources a seed should have held but did not. */
export function missingSources(held: string[], europepmc = false): string[] {
  const expected = europepmc ? [...FUSION_SOURCES, "europepmc"] : [...FUSION_SOURCES];
  return expected.filter((source) => !held.includes(source));
}

/** "found by N of 4 sources" for merged citation links; names the
 * sources when any of them sits outside the four record sources. */
export function confidenceLine(sources: string[]): string | null {
  if (sources.length === 0) return null;
  const known = sources.every((source) => (FUSION_SOURCES as readonly string[]).includes(source));
  if (known) {
    return `found by ${sources.length} of ${FUSION_SOURCES.length} sources`;
  }
  return `found by ${sources.length} sources: ${sources.join(", ")}`;
}
