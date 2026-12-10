import { CITED_MULTI_KEYS, type CitedSearchParams, type CitedUnit } from "@/lib/api";

/** The four question views plus Explore, which keeps the analyst tools. */
export type CitedTab = "overview" | "gaps" | "agreements" | "openaccess" | "units" | "explore";

/** Open access view: the series years and what one rows-table row is. */
export type CitedOaAxis = "citing" | "published";
export type CitedOaRows = "faculty" | "group" | "institute" | "publisher" | "agreement";

/** Explore sub-tabs; each renders one existing component. */
export type CitedView =
  | "publishers"
  | "journals"
  | "works"
  | "citing"
  | "cocitation"
  | "trend"
  | "age";

/** Every page state kept in the URL: the tab, the API filters, the counting
 * unit, and the per-tab view options. */
export type CitedParams = {
  tab: CitedTab;
  /** Explore sub-tab; unset reads as "publishers" and only matters on the
   * explore tab. */
  view?: CitedView;
  filters: CitedSearchParams; // exactly the hooks' argument; `need` is one of its multi keys
  unit: CitedUnit;
  sort?: string;
  dir?: "asc" | "desc";
  series?: string;
  measure?: string;
  /** Trend tab smoothing: 0 is raw, 1 to 3 are three-, five- and
   * seven-year means; unset reads as 0. */
  smooth?: 0 | 1 | 2 | 3;
  /** Trend tab: stack one publisher's years by OA group; `none` is the
   * unknown publisher, as in the `pub` filter. */
  split?: string;
  /** Trend tab: add the "all other publishers" line. */
  other?: boolean;
  threshold?: number;
  /** Works tab: leave out cited works whose metadata is not fetched yet;
   * unset reads as true. */
  fetched?: boolean;
  q?: string;
  /** Co-citation view: the focus journal, an OpenAlex source id or an
   * ISSN-L, as picked from the focus search. */
  focus?: string;
  /** Trend view: the picked publishers behind the "picked" series option. */
  pick: string[];
  /** Open access view: the series years; unset reads as citing year. */
  oaAxis?: CitedOaAxis;
  /** Open access view: what one row of the rows table is. */
  oaRows?: CitedOaRows;
  /** Open access view: the chart numbers; unset reads as share, the
   * default is never written to the URL. */
  oaMode?: "share" | "count";
};

export type UpdateCitedParams = (patch: Partial<CitedParams>) => void;

export const CITED_DEFAULTS: CitedParams = {
  tab: "overview",
  filters: {},
  unit: "references",
  pick: [],
};

const TABS: readonly CitedTab[] = [
  "overview",
  "gaps",
  "agreements",
  "openaccess",
  "units",
  "explore",
];
const VIEWS: readonly CitedView[] = [
  "publishers",
  "journals",
  "works",
  "citing",
  "cocitation",
  "trend",
  "age",
];
const UNITS: readonly CitedUnit[] = ["references", "cited", "citing", "authors"];
const LEVELS = ["faculty", "group", "institute"] as const;
const MEASURES = ["references", "share", "per1000", "needs", "needs_share"] as const;
const NEED_VALUES = ["closed", "bronze", "green"] as const;
const OA_ROWS: readonly CitedOaRows[] = ["faculty", "group", "institute", "publisher", "agreement"];

/** Sort values the API accepts, per explore view; anything else falls back
 * to the endpoint's own default. */
const VIEW_SORTS: Record<CitedView, readonly string[]> = {
  publishers: [
    "uncovered",
    "needs",
    "references",
    "share",
    "deal",
    "breadth",
    "age",
    "growth",
    "name",
  ],
  journals: ["uncovered", "needs", "references", "share", "deal", "breadth", "age", "name"],
  works: ["citing_works", "cited_by", "year"],
  citing: ["year", "references", "title"],
  cocitation: [],
  trend: [],
  age: [],
};

/** The explore view that applies to a param set: "publishers" is the
 * sub-tab default, and only explore has sub-tabs. */
export function citedView(p: { tab: CitedTab; view?: CitedView }): CitedView | undefined {
  return p.tab === "explore" ? (p.view ?? "publishers") : undefined;
}

/** The citing years a view reads when the URL has no `cy` and the year
 * lens is silent: overview, gaps and agreements judge current deals, so
 * they default to the last three years ending at `completeMax`, or at
 * the current calendar year with `partial`. Units and explore keep all
 * harvested years. Before the summary has answered, `completeMax` is
 * undefined and the window ends at the previous calendar year. */
export function defaultCitingWindow(
  tab: CitedTab,
  completeMax?: number,
  today: Date = new Date(),
  partial = false,
): string | undefined {
  if (tab !== "overview" && tab !== "gaps" && tab !== "agreements") return undefined;
  const end = partial ? today.getFullYear() : (completeMax ?? today.getFullYear() - 1);
  return `${end - 2}-${end}`;
}

/** The citing range one request counts: without `partial`, a range that
 * ends above the last complete year is cut at it, so a pasted link or a
 * header lens never counts the incomplete year. A range that starts
 * above the last complete year passes through; the API answers it with
 * an empty selection, like `cy=2030`. Open and closed ends both cut. */
export function completeRange(
  range: string | undefined,
  completeMax: number,
  partial: boolean | undefined,
): string | undefined {
  if (!range || partial) return range;
  const sep = range.indexOf("-");
  const lo = sep === -1 ? range : range.slice(0, sep);
  const hi = sep === -1 ? "" : range.slice(sep + 1);
  const cap = String(completeMax);
  if (lo && Number(lo) > completeMax) return range;
  if (sep === -1) return range;
  return `${lo}-${!hi || Number(hi) > completeMax ? cap : hi}`;
}

/** The citing years above the last complete year that the checkbox
 * names: one year ("2026"), a span after a pin ("2023 to 2026"), or the
 * current year when the data has none. */
export function incompleteYearsLabel(
  dataMax: number | undefined,
  completeMax: number,
  currentYear: number,
): string {
  if (dataMax === undefined || dataMax <= completeMax) return String(currentYear);
  if (dataMax === completeMax + 1) return String(dataMax);
  return `${completeMax + 1} to ${dataMax}`;
}

/** The end year of a citing range, or undefined when the end is open
 * ("2021-") or the range is empty. */
export function rangeEnd(range: string | undefined): number | undefined {
  if (!range) return undefined;
  const sep = range.indexOf("-");
  if (sep === -1) return Number(range);
  const hi = range.slice(sep + 1);
  return hi ? Number(hi) : undefined;
}

/** The same citing range with its end set to `year`; an open or missing
 * end gains one, and inverted or single-year collapses drop the range. */
export function withEnd(range: string | undefined, year: number): string | undefined {
  if (!range) return undefined;
  const sep = range.indexOf("-");
  if (sep === -1) {
    const lo = Number(range);
    return lo >= year ? undefined : `${range}-${year}`;
  }
  const loStr = range.slice(0, sep);
  const lo = loStr ? Number(loStr) : undefined;
  if (lo !== undefined && lo >= year) return undefined;
  return `${loStr}-${year}`;
}

/** `2021`, `2021-2023`, `2021-`, `-2024`; also negative/open age ranges like `-3--1` or `0-10`. */
const RANGE_RE = /^(?:(?:-?\d+)?-(?:-?\d+)?|-?\d+)$/;

/** `top:10` or a pipe-joined list of publisher ids; a broken `top:` form is
 * malformed rather than an id. */
function readSeries(raw: string | null): string | undefined {
  if (!raw) return undefined;
  if (raw.startsWith("top:")) return /^top:\d+$/.test(raw) ? raw : undefined;
  const parts = raw.split("|");
  return parts.length > 0 && parts.every(Boolean) ? raw : undefined;
}

export function readCitedParams(sp: URLSearchParams): CitedParams {
  const tabRaw = sp.get("tab");
  let tab: CitedTab = "overview";
  let view: CitedView | undefined;
  if (tabRaw && TABS.includes(tabRaw as CitedTab)) {
    tab = tabRaw as CitedTab;
  } else if (tabRaw === "scenario") {
    // The removed scenario tab lives on as the gaps view.
    tab = "gaps";
  } else if (tabRaw && VIEWS.includes(tabRaw as CitedView)) {
    // Legacy URLs kept working: an old analyst tab reads as an explore
    // sub-tab (the publishers default needs no explicit view).
    tab = "explore";
    if (tabRaw !== "publishers") view = tabRaw as CitedView;
  }
  if (tab === "explore") {
    const viewRaw = sp.get("view");
    if (viewRaw && viewRaw !== "publishers" && VIEWS.includes(viewRaw as CitedView)) {
      view = viewRaw as CitedView;
    }
  }

  const filters: CitedSearchParams = {};
  for (const key of CITED_MULTI_KEYS) {
    const values = (sp.get(key) ?? "")
      .split("|")
      .filter((v) =>
        key === "need" ? NEED_VALUES.includes(v as (typeof NEED_VALUES)[number]) : Boolean(v),
      );
    const isDefaultNeed = key === "need" && values.length === 1 && values[0] === "closed";
    if (values.length && !isDefaultNeed) {
      filters[key] = values;
    }
  }
  const level = sp.get("level");
  if (level && (LEVELS as readonly string[]).includes(level)) {
    filters.level = level as CitedSearchParams["level"];
  }
  for (const rangeKey of ["cy", "py", "age"] as const) {
    const raw = sp.get(rangeKey);
    if (raw && RANGE_RE.test(raw)) filters[rangeKey] = raw;
  }
  const deal = sp.get("deal");
  if (deal === "yes" || deal === "no") filters.deal = deal;
  const read = sp.get("read");
  if (read === "yes" || read === "no") filters.read = read;
  const partialRaw = sp.get("partial");
  if (partialRaw === "1" || partialRaw === "true") filters.partial = true;
  if (sp.get("clean") === "false") filters.clean = false;
  if (sp.get("own") === "exclude") filters.own = "exclude";

  const unitRaw = sp.get("unit");
  const unit: CitedUnit =
    unitRaw && UNITS.includes(unitRaw as CitedUnit) ? (unitRaw as CitedUnit) : "references";

  const sortRaw = sp.get("sort");
  const sorts = citedView({ tab, view });
  const sort = sorts && sortRaw && VIEW_SORTS[sorts].includes(sortRaw) ? sortRaw : undefined;
  const dirRaw = sp.get("dir");
  const dir = sorts && (dirRaw === "asc" || dirRaw === "desc") ? dirRaw : undefined;

  // Cocitation counts by works by default; its measures are works and
  // references. The other views keep their own measure values.
  const measureRaw = sp.get("measure");
  const measure =
    citedView({ tab, view }) === "cocitation"
      ? measureRaw === "references"
        ? "references"
        : undefined
      : measureRaw && (MEASURES as readonly string[]).includes(measureRaw)
        ? measureRaw
        : undefined;
  const smoothRaw = sp.get("smooth");
  const smoothVal =
    smoothRaw === "1" || smoothRaw === "2" || smoothRaw === "3"
      ? (Number.parseInt(smoothRaw, 10) as 1 | 2 | 3)
      : undefined;
  const smooth = smoothVal;
  const splitRaw = sp.get("split");
  const split = splitRaw || undefined;
  const otherRaw = sp.get("other");
  const other = otherRaw === "1" || otherRaw === "true" ? true : undefined;
  const thresholdRaw = sp.get("threshold");
  let threshold: number | undefined;
  if (thresholdRaw && /^\d+$/.test(thresholdRaw)) {
    const parsed = Number.parseInt(thresholdRaw, 10);
    // 10 is the API default; an explicit 10 reads as unset.
    threshold = parsed >= 0 && parsed !== 10 ? parsed : undefined;
  }
  const fetched = sp.get("fetched") === "0" ? false : undefined;
  const qRaw = sp.get("q")?.trim();
  const q = qRaw || undefined;

  const pick = (sp.get("pick") ?? "").split("|").filter(Boolean);
  const focus = sp.get("focus")?.trim() || undefined;

  const oaAxisRaw = sp.get("oaAxis");
  const oaAxis = oaAxisRaw === "citing" || oaAxisRaw === "published" ? oaAxisRaw : undefined;
  const oaRowsRaw = sp.get("oaRows");
  const oaRows = (OA_ROWS as readonly string[]).includes(oaRowsRaw ?? "")
    ? (oaRowsRaw as CitedOaRows)
    : undefined;
  const oaMode = sp.get("oaMode") === "count" ? ("count" as const) : undefined;

  return {
    tab,
    view,
    filters,
    unit,
    sort,
    dir,
    series: readSeries(sp.get("series")),
    measure,
    smooth,
    split,
    other,
    threshold,
    fetched,
    q,
    pick,
    focus,
    oaAxis,
    oaRows,
    oaMode,
  };
}

export function writeCitedParams(p: CitedParams): string {
  const sp = new URLSearchParams();
  if (p.tab !== "overview") sp.set("tab", p.tab);
  if (p.tab === "explore" && p.view && p.view !== "publishers") sp.set("view", p.view);
  for (const key of CITED_MULTI_KEYS) {
    if (p.filters[key]?.length) sp.set(key, p.filters[key]!.join("|"));
  }
  if (p.filters.level) sp.set("level", p.filters.level);
  for (const rangeKey of ["cy", "py", "age"] as const) {
    if (p.filters[rangeKey]) sp.set(rangeKey, p.filters[rangeKey]!);
  }
  if (p.filters.deal) sp.set("deal", p.filters.deal);
  if (p.filters.read) sp.set("read", p.filters.read);
  if (p.filters.partial) sp.set("partial", "1");
  if (p.filters.clean === false) sp.set("clean", "false");
  if (p.filters.own === "exclude") sp.set("own", "exclude");
  if (p.unit !== "references") sp.set("unit", p.unit);
  if (p.sort) sp.set("sort", p.sort);
  if (p.dir) sp.set("dir", p.dir);
  if (p.series && p.series !== "top:10") sp.set("series", p.series);
  // "works" is the cocitation default, "references" the other views'.
  if (p.measure && p.measure !== (citedView(p) === "cocitation" ? "works" : "references"))
    sp.set("measure", p.measure);
  if (p.smooth) sp.set("smooth", String(p.smooth));
  if (p.split) sp.set("split", p.split);
  if (p.other) sp.set("other", "1");
  if (p.threshold !== undefined && p.threshold !== 10) sp.set("threshold", String(p.threshold));
  if (p.fetched === false) sp.set("fetched", "0");
  if (p.q) sp.set("q", p.q);
  if (p.pick?.length) sp.set("pick", p.pick.join("|"));
  if (p.focus) sp.set("focus", p.focus);
  if (p.oaAxis) sp.set("oaAxis", p.oaAxis);
  if (p.oaMode === "count") sp.set("oaMode", "count");
  if (p.oaRows) sp.set("oaRows", p.oaRows);
  return sp.toString();
}

export function hasActiveCitedFilters(p: CitedParams): boolean {
  const f = p.filters;
  return Boolean(
    f.cy ||
      f.py ||
      f.age ||
      f.level ||
      f.deal ||
      f.read ||
      f.clean === false ||
      f.own === "exclude" ||
      CITED_MULTI_KEYS.some((key) => f[key]?.length),
  );
}
