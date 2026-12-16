/**
 * Pure geometry and counting for the results views (network, clusters,
 * timeline, overview). No React and no DOM, so the views stay thin and
 * the rules are testable.
 */

import type { ResultRow } from "@/lib/mapper/results";

/** Rows the network needs; the views pass ResultRow. */
export type NetworkRow = Pick<
  ResultRow,
  "work_id" | "state" | "rank" | "score" | "title" | "authors" | "year" | "cluster"
>;

/** The network draws the best candidates plus every seed and kept paper. */
export const NETWORK_NODE_CAP = 200;

/** Papers that carry a static "FirstAuthor Year" label in the network. */
export const NETWORK_LABEL_COUNT = 30;

/** Theme colors (app/globals.css): seeds are the primary orange, kept
 * papers the secondary navy; candidates take their topic-group color. */
export const STATE_COLORS: Record<"core" | "included", string> = {
  core: "#f06e00",
  included: "#14274c",
};

/** No topic group: muted grey (globals.css --muted-foreground family). */
export const NO_CLUSTER_COLOR = "#8a939e";

/** Fixed, colorblind-safe palette (Okabe-Ito, minus the orange and
 * vermillion that stand for seeds here). Clusters cycle through it. */
export const CLUSTER_COLORS = [
  "#0072b2",
  "#009e73",
  "#cc79a7",
  "#56b4e9",
  "#f0e442",
  "#7b52ab",
  "#8c613c",
] as const;

export function clusterColor(cluster: number | null): string {
  if (cluster === null) return NO_CLUSTER_COLOR;
  return CLUSTER_COLORS[cluster % CLUSTER_COLORS.length];
}

/** Node set of the network: the top `cap` visible rows by score, plus
 * every seed and kept paper from the full result set (they may be
 * filtered out of `visible`). */
export function pickNetworkNodes(
  visible: Pick<NetworkRow, "work_id" | "score" | "rank">[],
  all: Pick<NetworkRow, "work_id" | "state">[],
  cap = NETWORK_NODE_CAP,
): Set<number> {
  const picked = new Set<number>();
  const byScore = [...visible].sort((a, b) => b.score - a.score || a.rank - b.rank).slice(0, cap);
  for (const row of byScore) picked.add(row.work_id);
  for (const row of all) {
    if (row.state === "core" || row.state === "included") picked.add(row.work_id);
  }
  return picked;
}

/** Edges kept when only a subset of nodes is drawn. */
export function restrictEdges(edges: [number, number][], ids: Set<number>): [number, number][] {
  return edges.filter(([a, b]) => ids.has(a) && ids.has(b));
}

/** Surname of the first author, tolerating "Last, First" and
 * "First Last" orders; "" when there is no author. */
export function firstSurname(authors: string[]): string {
  const first = (authors[0] ?? "").split(",")[0].trim();
  return first.split(/\s+/).filter(Boolean).slice(-1)[0] ?? "";
}

/** Truncate for canvas labels and tooltips. */
export function truncate(text: string, max: number): string {
  return text.length <= max ? text : `${text.slice(0, max - 1).trimEnd()}…`;
}

/** Static network label: "Surname Year"; falls back to the surname
 * alone, or a short title when no author is known. */
export function networkLabel(row: Pick<NetworkRow, "title" | "authors" | "year">): string {
  const surname = firstSurname(row.authors);
  if (surname && row.year !== null) return `${surname} ${row.year}`;
  if (surname) return surname;
  return truncate(row.title, 24);
}

/** Text a hover shows: "{title} ({year})" is built by the caller so the
 * surrounding words stay translatable. */
export function hoverTitle(row: Pick<NetworkRow, "title" | "year">, max = 60): string {
  const title = truncate(row.title, max);
  return row.year === null ? title : `${title} (${row.year})`;
}

export type Bar = {
  value: string | number;
  label: string;
  count: number;
  seeds: number;
  kept: number;
};

/** One overview bar per distinct value: total count plus how much of it
 * is seeds and kept, so the bar shows the mix of states. */
export function stateBars(
  values: { value: string | number; seed: boolean; kept: boolean }[],
  limit: number,
): Bar[] {
  const bars = new Map<string | number, Bar>();
  for (const { value, seed, kept } of values) {
    if (value === null || value === undefined || value === "") continue;
    const bar = bars.get(value) ?? { value, label: String(value), count: 0, seeds: 0, kept: 0 };
    bar.count += 1;
    if (seed) bar.seeds += 1;
    if (kept) bar.kept += 1;
    bars.set(value, bar);
  }
  return [...bars.values()]
    .sort((a, b) => b.count - a.count || String(a.value).localeCompare(String(b.value)))
    .slice(0, limit);
}

export type StateRow = Pick<
  ResultRow,
  "state" | "venue" | "topic" | "year" | "methods" | "authors"
>;

/** Overview bars for venues, topics, years, authors and methods of the
 * visible rows. `pick` may return several values per row. */
export function overviewBars(
  rows: StateRow[],
  pick: (row: StateRow) => (string | number | null | undefined)[],
  limit: number,
): Bar[] {
  const values: { value: string | number; seed: boolean; kept: boolean }[] = [];
  for (const row of rows) {
    const seed = row.state === "core";
    const kept = row.state === "included";
    for (const value of pick(row)) values.push({ value: value as string | number, seed, kept });
  }
  return stateBars(values, limit);
}

/** Centroid of each topic group over the placed rows, for the labels
 * on the cluster map. */
export function clusterCentroids(
  rows: Pick<ResultRow, "cluster" | "x" | "y">[],
): Map<number, { x: number; y: number; count: number }> {
  const sums = new Map<number, { x: number; y: number; count: number }>();
  for (const row of rows) {
    if (row.cluster === null || row.x === null || row.y === null) continue;
    const sum = sums.get(row.cluster) ?? { x: 0, y: 0, count: 0 };
    sum.x += row.x;
    sum.y += row.y;
    sum.count += 1;
    sums.set(row.cluster, sum);
  }
  const centroids = new Map<number, { x: number; y: number; count: number }>();
  for (const [cluster, sum] of sums) {
    centroids.set(cluster, { x: sum.x / sum.count, y: sum.y / sum.count, count: sum.count });
  }
  return centroids;
}

/** Year axis ticks: a step that yields at most ~8 labels. */
export function yearTicks(min: number, max: number): number[] {
  const span = Math.max(1, max - min);
  const steps = [1, 2, 5, 10, 20, 25, 50, 100];
  const step = steps.find((s) => span / s <= 8) ?? 100;
  const first = Math.ceil(min / step) * step;
  const ticks: number[] = [];
  for (let year = first; year <= max; year += step) ticks.push(year);
  return ticks;
}

/** [min, max] of a list of years, padded so single-year lists still
 * give a usable axis. */
export function yearExtent(years: number[]): [number, number] {
  const min = Math.min(...years);
  const max = Math.max(...years);
  return min === max ? [min - 3, max + 3] : [min, max];
}
