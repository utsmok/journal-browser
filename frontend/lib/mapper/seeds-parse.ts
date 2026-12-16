/**
 * Cleaning for the seeds stage inputs, before anything reaches the
 * import or match endpoints. Pure helpers: the citation-js parsing
 * itself stays in the stage component (dynamic import keeps the
 * parser out of the main bundle); this module reads its CSL output.
 */

/** One pasted reference or title for the match endpoint. */
export type ReferenceDraft = {
  title: string;
  authors: string[];
  year: number | null;
  doi: string | null;
};

/** What one citation-file entry can contribute: ids go to seed import,
 * titles without ids go to title matching. */
export type CitationSplit = { ids: string[]; refs: ReferenceDraft[] };

/** Split a paste box into ids. Separators are line breaks, commas,
 * semicolons, tabs and spaces; doi.org links and scheme:value forms
 * pass through (the backend parses them). Bare OpenAlex ids (W123)
 * gain their scheme, because `pid_for` does not accept them bare.
 * Duplicates collapse case-insensitively, keeping the first spelling. */
export function splitSeedIds(text: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of text.split(/[\s,;]+/)) {
    const id = raw.trim();
    if (!id) continue;
    const normalized = /^w\d+$/i.test(id) ? `openalex:${id}` : id;
    const key = normalized.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(normalized);
  }
  return out;
}

const text = (value: unknown): string => (typeof value === "string" ? value : "");

/** CSL entries reach this module as untyped JSON; one guard keeps the
 * field reads checked. */
function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

/** Author strings for the match endpoint: the scorer compares family
 * names, so "Family, Given" is safe for every entry. */
function authorName(author: unknown): string {
  const record = asRecord(author);
  const family = text(record["family"]);
  const given = text(record["given"]);
  const name = text(record["name"]);
  if (family && given) return `${family}, ${given}`;
  return family || given || name;
}

function firstYear(issued: unknown): number | null {
  const parts = (issued as { "date-parts"?: unknown } | null)?.["date-parts"];
  const first = Array.isArray(parts) ? parts[0] : undefined;
  const year = Array.isArray(first) ? first[0] : undefined;
  return typeof year === "number" && Number.isInteger(year) ? year : null;
}

/** Split citation-js CSL entries: an entry with a DOI (or PMID) is an
 * id for seed import; a title without an id is a reference draft for
 * title matching. Entries with neither are dropped. */
export function splitCitationEntries(entries: unknown): CitationSplit {
  const ids: string[] = [];
  const refs: ReferenceDraft[] = [];
  for (const entry of Array.isArray(entries) ? entries : []) {
    const e = asRecord(entry);
    const title = text(e["title"]).trim();
    const doi = text(e["DOI"]).trim() || null;
    const pmid = text(e["PMID"]).trim();
    const id = doi ?? (pmid ? `pmid:${pmid}` : null);
    if (id) {
      ids.push(id);
    } else if (title) {
      const authors = Array.isArray(e["author"])
        ? e["author"].map(authorName).filter((name) => name)
        : [];
      refs.push({ title, authors, year: firstYear(e["issued"]), doi: null });
    }
  }
  return { ids, refs };
}

/** One match endpoint call takes at most 25 references. */
export function chunk<T>(rows: T[], size: number): T[][] {
  const out: T[][] = [];
  for (let i = 0; i < rows.length; i += size) out.push(rows.slice(i, i + size));
  return out;
}

const ID_TOKEN =
  /^(doi:)?(https?:\/\/(?:(dx\.)?doi\.org\/)?)?10\.\d{4,9}\/\S+$|^pmid:?\d{5,9}$|^\d{5,9}$|^pmcid:?(pmc)?id?\d+$|^arxiv:\S+$|^openalex:?\S+$|^[Ww]\d+$/i;

/** True for tokens the seed import endpoint can resolve (DOIs, PMIDs,
 * PMCIDs, arXiv and OpenAlex ids). */
export function looksLikeId(token: string): boolean {
  return ID_TOKEN.test(token.trim());
}

/** Split the paste box into resolvable ids and reference lines. A line
 * whose every token looks like an id goes to the import endpoint; any
 * other line is one pasted reference for title matching. */
export function splitPasteEntries(text: string): { ids: string[]; refs: string[] } {
  const ids: string[] = [];
  const refs: string[] = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    const tokens = line.split(/[\s,;]+/).filter(Boolean);
    if (tokens.length > 0 && tokens.every(looksLikeId)) {
      ids.push(...splitSeedIds(line));
    } else {
      refs.push(line);
    }
  }
  return { ids, refs };
}
