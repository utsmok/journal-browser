"use client";

/**
 * Client-side exports of checked or visible results. RIS reuses the
 * map's citation-js pipeline (downloads.toRis); CSV reuses its RFC 4180
 * writer (downloads.csvRows).
 */
import { csvRows, downloadText, saveCsv, toRis } from "@/components/mapper/map/downloads";
import type { Paper } from "@/components/mapper/map/types";

import type { ResultRow } from "@/lib/mapper/results";

/** Map a result row onto the map-paper shape downloads.ts exports. Only
 * the fields the RIS/BibTeX writers read are meaningful; the rest are
 * placeholders the writers never touch. */
export function exportPaper(row: ResultRow): Paper {
  return {
    id: row.openalex_id ?? String(row.work_id),
    work_id: String(row.work_id),
    doi: row.doi,
    title: row.title,
    year: row.year,
    cites: row.cited_by_count,
    venue: row.venue,
    authors: row.authors.join(", "),
    inst: false,
    instPeople: [],
    instGroups: [],
    topic: row.topic,
    abstract: null,
    methods: row.methods,
    targets: [],
    probes: [],
    refs: [],
    x: 0,
    y: 0,
    cluster: row.cluster ?? 0,
  };
}

const CSV_HEADER = [
  "Rank",
  "Score",
  "Title",
  "Authors",
  "Year",
  "Venue",
  "Type",
  "Citations",
  "State",
  "Methods",
  "Group",
  "Topic",
  "DOI",
  "OpenAlex",
  "Reasons",
];

/** One CSV per RFC 4180, with DOI and OpenAlex links, the score and the
 * plain-language reasons (caller words them, so they come in as text). */
export function resultsCsv(rows: ResultRow[], reasonsText: (row: ResultRow) => string): string {
  return csvRows(
    CSV_HEADER,
    rows.map((row) => [
      row.rank,
      row.score,
      row.title,
      row.authors.join("; "),
      row.year ?? "",
      row.venue ?? "",
      row.type ?? "",
      row.cited_by_count,
      row.state,
      row.methods.join("; "),
      row.cluster === null ? "" : String(row.cluster),
      row.topic ?? "",
      row.doi ? `https://doi.org/${row.doi}` : "",
      row.openalex_id ? `https://openalex.org/${row.openalex_id}` : "",
      reasonsText(row),
    ]),
  );
}

export function downloadResultsCsv(
  rows: ResultRow[],
  reasonsText: (row: ResultRow) => string,
): void {
  // resultsCsv already joins the lines; saveCsv adds the Excel BOM.
  saveCsv("search-results.csv", [resultsCsv(rows, reasonsText)]);
}

export async function downloadResultsRis(rows: ResultRow[]): Promise<void> {
  downloadText(
    "search-results.ris",
    await toRis(rows.map(exportPaper)),
    "application/x-research-info-systems;charset=utf-8",
  );
}
