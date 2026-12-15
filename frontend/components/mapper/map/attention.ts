import type { Cell, Method, Target } from "./types";

/** The gap/'gap and deficit' label rule, computed frontend-side from the
 * flags the backend already judged (cell.gap = fewer than gap_papers papers
 * in a bench row; cell.verdict = calibrated comparison with the expected
 * count). The thresholds themselves live in the spec, not here. */

export const isBenchRow = (abstraction: string) =>
  abstraction === "in vitro" || abstraction === "ex vivo";

/** The label for tooltips and legends; empty when there is nothing to say. */
export function verdictLabel(cell: Pick<Cell, "gap" | "verdict">, dismissed = false): string {
  const gap = cell.gap && !dismissed;
  if (!gap) return cell.verdict ?? "";
  return cell.verdict === "deficit" ? "gap and deficit" : "gap";
}

/** The bench cell with the largest shortfall against its expected count, for
 * the worked example under the matrix. */
export function largestBenchDeficit(
  methods: Method[],
  targets: Target[],
  cells: Cell[],
): { method: Method; target: Target; cell: Cell } | null {
  const methodById = new Map(methods.map((m) => [m.id, m] as const));
  const targetById = new Map(targets.map((t) => [t.id, t] as const));
  let best: { method: Method; target: Target; cell: Cell } | null = null;
  for (const cell of cells) {
    const method = methodById.get(cell.m);
    if (!method || !isBenchRow(method.abstraction) || cell.verdict !== "deficit") continue;
    if (!best || (cell.expected ?? 0) - cell.total > (best.cell.expected ?? 0) - best.cell.total) {
      const target = targetById.get(cell.t);
      if (target) best = { method, target, cell };
    }
  }
  return best;
}
