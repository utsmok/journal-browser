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

/** ForceAtlas2 iterations when the layout starts from stored positions
 * (DESIGN.md 329-330: a warm start needs only a short re-layout). */
export const WARM_LAYOUT_ITERATIONS = 20;

export type GraphCandidate = Scored<{
  work_id: number;
  state: "core" | "included" | "candidate" | "excluded";
  title: string;
  features: Feature;
}>;

export type GraphPosition = { x: number; y: number };

/** localStorage key prefix; the project id completes it. One prefix
 * keeps save and load in lockstep. */
const LAYOUT_KEY_PREFIX = "mapper.explore-layout.";

/** Node positions persisted per project (localStorage), so a re-layout
 * warm-starts FA2. Anything unreadable counts as no layout. */
export function loadGraphLayout(projectId: string): Record<string, GraphPosition> {
  if (typeof window === "undefined") return {};
  try {
    const raw = window.localStorage.getItem(LAYOUT_KEY_PREFIX + projectId);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return {};
    const out: Record<string, GraphPosition> = {};
    for (const [id, value] of Object.entries(parsed as Record<string, unknown>)) {
      const pos = value as { x?: unknown; y?: unknown };
      if (typeof pos?.x === "number" && typeof pos?.y === "number") {
        out[id] = { x: pos.x, y: pos.y };
      }
    }
    return out;
  } catch {
    return {};
  }
}

/** Persist one layout round for the next mount. Quota or privacy-mode
 * failures just mean a cold layout next time. */
export function saveGraphLayout(projectId: string, positions: Record<string, GraphPosition>): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(LAYOUT_KEY_PREFIX + projectId, JSON.stringify(positions));
  } catch {
    // Storage unavailable: the next layout starts cold.
  }
}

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
