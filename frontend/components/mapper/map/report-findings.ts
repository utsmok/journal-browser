/** Findings templates over the computed facts of a built map (the
 * mapbuild.py output). Every sentence is derived from map.json numbers,
 * the query counts, and the curation stars; no text is generated. Pure
 * module so vitest can run the templates against a fixture. */

import { formatInt } from "@/lib/format";
import type { Cell, MapData, Quote } from "@/components/mapper/map/types";

/** Which view (or stage) backs a finding; the report tab turns it into a
 * link that switches tabs, and the query stage via setStage. */
export type ReportViewId = "matrix" | "map" | "closest" | "institution" | "query";

export const REPORT_VIEW_LABELS: Record<ReportViewId, string> = {
  matrix: "Gap matrix",
  map: "Literature map",
  closest: "Closest work",
  institution: "Institution view",
  query: "Query stage",
};

export type ReportFinding = { view: ReportViewId; sentence: string };

/** The curation state written by the star/hide controls
 * (project.settings["curation"], PUT map/curation); read defensively so a
 * shape change degrades to "no stars" instead of a crash. */
export type Curation = {
  works: Record<string, { starred?: boolean; hidden?: boolean }>;
  quotes: Record<string, { starred?: boolean; hidden?: boolean }>;
  matrix: { hiddenRows?: string[]; hiddenCols?: string[] };
};

export function readCuration(settings: Record<string, unknown> | undefined | null): Curation {
  const raw = (settings ?? {})["curation"] as Curation | undefined;
  return { works: raw?.works ?? {}, quotes: raw?.quotes ?? {}, matrix: raw?.matrix ?? {} };
}

/** The curation key of a quote: its url and full text, joined with "::". */
export const quoteKey = (q: Pick<Quote, "url" | "quote">): string => `${q.url}::${q.quote}`;

export type Trend = "rising" | "falling" | "flat";
/** Direction of the yearly counts over the recent buckets: the later half
 * against the earlier half of the last 10 years with counts. Null when the
 * cell spans too few years to say anything. */
export function trendFromYears(years: Record<string, number>): Trend | null {
  const entries = Object.entries(years)
    .filter(([year, count]) => /^\d{4}$/.test(year) && count > 0)
    .sort(([a], [b]) => Number(a) - Number(b))
    .slice(-10);
  if (entries.length < 4) return null;
  const half = Math.floor(entries.length / 2);
  const earlier = entries.slice(0, half).reduce((total, row) => total + row[1], 0);
  const later = entries.slice(half).reduce((total, row) => total + row[1], 0);
  if (earlier === 0) return later > 0 ? "rising" : null;
  const ratio = later / earlier;
  if (ratio >= 1.25) return "rising";
  if (ratio <= 0.75) return "falling";
  return "flat";
}

/** The slice of the query stage counts (CountsOut) the coverage finding
 * uses; null until the user runs the live counts. */
export type CoverageFacts = {
  total: number;
  coreCovered: number;
  coreTotal: number;
  missed: number;
} | null;

function yearSpan(years: Record<string, number>): [string, string] | null {
  const found = Object.keys(years)
    .filter((year) => /^\d{4}$/.test(year) && years[year] > 0)
    .sort();
  return found.length > 0 ? [found[0], found[found.length - 1]] : null;
}

function verdictSentence(
  word: string,
  methodLabel: string,
  targetLabel: string,
  total: number,
  expected: number,
  years: Record<string, number>,
): string {
  const trend = trendFromYears(years);
  const span = yearSpan(years);
  const trendPart =
    trend && span ? ` The yearly count is ${trend} from ${span[0]} to ${span[1]}.` : "";
  return `${word} in ${methodLabel} work on ${targetLabel}: ${formatInt(total)} papers where ${formatInt(
    Math.round(expected),
  )} are expected.${trendPart}`;
}

function closestPick<T extends { work_id: string | number }>(
  closest: T[],
  works: Curation["works"],
): { pick: T; starred: boolean } | null {
  const visible = closest.filter((c) => !works[String(c.work_id)]?.hidden);
  const starred = visible.find((c) => works[String(c.work_id)]?.starred);
  const pick = starred ?? visible[0];
  return pick ? { pick, starred: Boolean(starred) } : null;
}

function quotePick(quotes: Quote[], curation: Curation): { quote: Quote; starred: boolean } | null {
  const visible = quotes.filter((q) => !curation.quotes[quoteKey(q)]?.hidden);
  const starred = visible.find((q) => curation.quotes[quoteKey(q)]?.starred);
  const quote = starred ?? visible[0];
  return quote ? { quote, starred: Boolean(starred) } : null;
}

/** One finding per fact, in presentation order: the map overview, the gap
 * verdicts with trends, the absolute gaps, the closest works and quotes,
 * the institution counts, and the query coverage when it was computed. */
export function buildFindings(
  map: MapData,
  curation: Curation = { works: {}, quotes: {}, matrix: {} },
  coverage: CoverageFacts = null,
): ReportFinding[] {
  const findings: ReportFinding[] = [];
  const methodById = new Map(map.methods.map((m) => [m.id, m] as const));
  const targetById = new Map(map.targets.map((t) => [t.id, t] as const));
  // Cells of matrix rows or columns the user hid stay out of the findings.
  const hiddenRows = new Set(curation.matrix.hiddenRows ?? []);
  const hiddenCols = new Set(curation.matrix.hiddenCols ?? []);
  const matrixVisible = (cell: Cell) => !hiddenRows.has(cell.m) && !hiddenCols.has(cell.t);

  findings.push({
    view: "map",
    sentence: `The map holds ${formatInt(map.papers.length)} ${
      map.papers.length === 1 ? "paper" : "papers"
    } across ${map.methods.length} approaches and ${map.targets.length} targets.`,
  });

  const judged = map.cells.filter(
    (c) =>
      matrixVisible(c) &&
      c.verdict &&
      c.expected !== null &&
      methodById.has(c.m) &&
      targetById.has(c.t),
  );
  const byShortfall = (a: (typeof judged)[number], b: (typeof judged)[number]) =>
    b.expected! - b.total - (a.expected! - a.total);
  for (const cell of judged
    .filter((c) => c.verdict === "deficit")
    .sort(byShortfall)
    .slice(0, 3)) {
    findings.push({
      view: "matrix",
      sentence: verdictSentence(
        "Deficit",
        methodById.get(cell.m)!.label,
        targetById.get(cell.t)!.label,
        cell.total,
        cell.expected!,
        cell.years,
      ),
    });
  }
  const surplus = judged.filter((c) => c.verdict === "surplus").sort(byShortfall)[0];
  if (surplus) {
    findings.push({
      view: "matrix",
      sentence: verdictSentence(
        "Surplus",
        methodById.get(surplus.m)!.label,
        targetById.get(surplus.t)!.label,
        surplus.total,
        surplus.expected!,
        surplus.years,
      ),
    });
  }
  const absoluteGaps = map.cells.filter((c) => c.gap && matrixVisible(c)).length;
  if (absoluteGaps > 0) {
    findings.push({
      view: "matrix",
      sentence: `${formatInt(absoluteGaps)} approach and target ${absoluteGaps === 1 ? "pair is" : "pairs are"} an absolute gap with too few papers to compare.`,
    });
  }

  for (const probe of map.probes) {
    const found = closestPick(probe.closest, curation.works);
    if (found) {
      const { pick, starred } = found;
      findings.push({
        view: "closest",
        sentence: `Closest to ${probe.label}: ${pick.title}${pick.year ? ` (${pick.year})` : ""}${
          starred ? ", the starred pick" : ""
        }.`,
      });
    }
  }

  const quote = quotePick(map.quotes, curation);
  if (quote) {
    const text = quote.quote.quote;
    const example = text.length > 140 ? `${text.slice(0, 140).trimEnd()}…` : text;
    findings.push({
      view: "closest",
      sentence: `${formatInt(map.quotes.length)} review sentences name the gap; for example: "${example}"`,
    });
  }

  const inst = map.institution;
  if (inst.name) {
    const instPapers = map.papers.filter((p) => p.inst).length;
    const instPeople = inst.people.filter((p) => p.papers.length > 0).length;
    if (instPapers > 0) {
      const topPartner = [...inst.partners].sort((a, b) => b.count - a.count)[0];
      const partnerPart = topPartner
        ? `; the most common external partner is ${topPartner.name} (${formatInt(topPartner.count)} papers)`
        : "";
      findings.push({
        view: "institution",
        sentence: `${formatInt(instPapers)} ${instPapers === 1 ? "paper" : "papers"} in the map have an author from ${inst.name}, written by ${formatInt(instPeople)} ${instPeople === 1 ? "person" : "people"}${partnerPart}.`,
      });
    }
  }

  if (coverage) {
    findings.push({ view: "query", sentence: coverageSentence(coverage) });
  }

  return findings;
}

/** The query-coverage sentence, shared by the findings list and the
 * Markdown report. */
function coverageSentence(coverage: NonNullable<CoverageFacts>): string {
  return `The query matches ${formatInt(coverage.total)} works and covers ${formatInt(
    coverage.coreCovered,
  )} of ${formatInt(coverage.coreTotal)} core papers${
    coverage.missed > 0 ? `; ${formatInt(coverage.missed)} core papers sit outside it` : ""
  }.`;
}

/** The report as a Markdown download: the findings, the closest works and
 * quotes with their links, the institution counts, and the query coverage. */
export function buildReportMarkdown(
  map: MapData,
  curation: Curation = { works: {}, quotes: {}, matrix: {} },
  coverage: CoverageFacts = null,
  projectName?: string,
): string {
  const lines: string[] = [];
  lines.push(`# Literature map: ${projectName || map.generated_from.project_name}`);
  lines.push("");
  lines.push(
    `Built ${map.generated ?? "on an unknown date"}. ${formatInt(map.papers.length)} papers, ${map.methods.length} approaches, ${map.targets.length} targets.`,
  );
  if (map.meta.brief) {
    lines.push("");
    lines.push(map.meta.brief);
  }

  lines.push("");
  lines.push("## Findings");
  const findings = buildFindings(map, curation, coverage);
  if (findings.length === 0) {
    lines.push("_No findings: harvest and build the map first._");
  }
  for (const finding of findings) {
    lines.push(`- ${finding.sentence} (${REPORT_VIEW_LABELS[finding.view]})`);
  }

  lines.push("");
  lines.push("## Closest existing work");
  const probeRows = map.probes
    .map((probe) => ({ probe, found: closestPick(probe.closest, curation.works) }))
    .filter(({ found }) => found);
  if (probeRows.length === 0) {
    lines.push("- No gap probes are part of this map specification.");
  }
  for (const { probe, found } of probeRows) {
    const { pick, starred } = found!;
    const href = pick.doi
      ? `https://doi.org/${pick.doi}`
      : pick.openalex_id
        ? `https://openalex.org/${pick.openalex_id}`
        : null;
    const link = href ? ` ([link](${href}))` : "";
    lines.push(
      `- ${probe.label}: ${pick.title}${pick.year ? ` (${pick.year})` : ""}${starred ? ", starred" : ""}${link}`,
    );
  }

  lines.push("");
  lines.push("## Gap sentences from reviews");
  const quotes = map.quotes.filter((q) => !curation.quotes[quoteKey(q)]?.hidden);
  if (quotes.length === 0) {
    lines.push("- No gap sentences were extracted for this map.");
  }
  for (const q of quotes) {
    const starred = curation.quotes[quoteKey(q)]?.starred ? " (starred)" : "";
    lines.push(`- "${q.quote}"${starred} ([source](${q.url}))`);
  }

  const inst = map.institution;
  if (inst.name) {
    const instPapers = map.papers.filter((p) => p.inst).length;
    const instPeople = inst.people.filter((p) => p.papers.length > 0).length;
    lines.push("");
    lines.push("## Institution");
    if (instPapers > 0) {
      lines.push(
        `- ${inst.name}: ${formatInt(instPapers)} ${instPapers === 1 ? "paper" : "papers"} by ${formatInt(instPeople)} ${instPeople === 1 ? "person" : "people"}.`,
      );
    }
    const top = <T extends { name: string; count: number }>(rows: T[], n = 3) =>
      [...rows]
        .sort((a, b) => b.count - a.count)
        .slice(0, n)
        .map((row) => `${row.name} (${formatInt(row.count)} papers)`);
    if (inst.partners.length > 0) lines.push(`- Partners: ${top(inst.partners).join(", ")}.`);
    if (inst.funders.length > 0) lines.push(`- Funders: ${top(inst.funders).join(", ")}.`);
    if (inst.journals.length > 0) {
      lines.push(
        `- Journals: ${top(inst.journals.map((j) => ({ name: j.title, count: j.count }))).join(
          ", ",
        )}.`,
      );
    }
  }

  if (coverage) {
    lines.push("");
    lines.push("## Query coverage");
    lines.push(`- ${coverageSentence(coverage)}`);
  }

  lines.push("");
  return lines.join("\n");
}
