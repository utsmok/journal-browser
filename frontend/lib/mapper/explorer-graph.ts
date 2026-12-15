/**
 * Which papers the sigma graph shows, decided in pure code so the cap
 * and the edge filter are testable without the renderer. The graph
 * component (components/mapper/stages/explore/graph.tsx) consumes the
 * picked id set.
 */

import type { Feature, Scored } from "@/lib/mapper/scoring";

/** Rendered nodes are capped so the layout stays interactive. */
export const GRAPH_NODE_CAP = 500;

/** ForceAtlas2 iterations per layout; the synchronous layout replaces a
 * worker at this size. */
export const GRAPH_LAYOUT_ITERATIONS = 80;

export type GraphCandidate = Scored<{
  work_id: number;
  state: "core" | "included" | "candidate" | "excluded";
  title: string;
  features: Feature;
}>;

/** Mean-of-ranks combined score: lower is better; unscored rows last. */
function combinedRank(row: { scores: { combined: number | null; linkCount: number } }): number {
  if (row.scores.combined == null) return Number.POSITIVE_INFINITY;
  return row.scores.combined;
}

/** Every selection paper is drawn; candidates fill the remaining
 * budget, best combined rank first (ties and fallbacks by link count). */
export function pickedGraphNodes(
  selectionIds: number[],
  candidates: GraphCandidate[],
  cap = GRAPH_NODE_CAP,
): Set<number> {
  const picked = new Set<number>(selectionIds);
  const ranked = [...candidates]
    .filter((row) => !picked.has(row.work_id))
    .sort((a, b) => combinedRank(a) - combinedRank(b) || b.scores.linkCount - a.scores.linkCount);
  for (const row of ranked) {
    if (picked.size >= cap) break;
    picked.add(row.work_id);
  }
  return picked;
}

/** Stored edges restricted to pairs whose ends are both drawn. */
export function pickedGraphEdges(
  edges: [number, number][],
  picked: Set<number>,
): [number, number][] {
  const out: [number, number][] = [];
  const seen = new Set<string>();
  for (const [a, b] of edges) {
    if (!picked.has(a) || !picked.has(b) || a === b) continue;
    const key = a < b ? `${a}-${b}` : `${b}-${a}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(a < b ? [a, b] : [b, a]);
  }
  return out;
}
