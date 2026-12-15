/** Map curation: the user's cluster renames, hidden and merged clusters,
 * starred or hidden closest works and quotes, and hidden matrix axes.
 * Stored server-side in MapperProject.settings["curation"] via
 * PUT /projects/{id}/map/curation and read back on GET /map, so every
 * choice survives a reload; starred items feed the report. */

import type { Cluster, Paper } from "@/components/mapper/map/types";

export type ClusterCuration = {
  label?: string;
  hidden?: boolean;
  /** This cluster's papers now belong to the cluster with this id. */
  mergedInto?: number;
};

export type ItemCuration = { starred?: boolean; hidden?: boolean };

export type MatrixCuration = { hiddenRows?: string[]; hiddenCols?: string[] };

export type Curation = {
  clusters?: Record<string, ClusterCuration>;
  /** Closest works, keyed by work_id. */
  works?: Record<string, ItemCuration>;
  /** Gap quotes, keyed by quoteKey(url, quote). */
  quotes?: Record<string, ItemCuration>;
  matrix?: MatrixCuration;
};

export function emptyCuration(): Curation {
  return {};
}

/** Tolerant read of the stored JSONB; unknown shapes are skipped. */
export function readCuration(raw: unknown): Curation {
  const obj = (raw ?? {}) as Record<string, unknown>;
  const out: Curation = {};
  const items = (section: unknown): Record<string, ItemCuration> | undefined => {
    if (section === null || typeof section !== "object") return undefined;
    const entries = Object.entries(section as Record<string, unknown>);
    return entries.length > 0
      ? (Object.fromEntries(entries) as Record<string, ItemCuration>)
      : undefined;
  };
  if (obj.clusters !== null && typeof obj.clusters === "object") {
    const clusters: Record<string, ClusterCuration> = {};
    for (const [id, value] of Object.entries(obj.clusters as Record<string, unknown>)) {
      if (value === null || typeof value !== "object") continue;
      const o = value as Record<string, unknown>;
      clusters[id] = {
        label: typeof o.label === "string" && o.label.trim() ? o.label : undefined,
        hidden: o.hidden === true || undefined,
        mergedInto: typeof o.mergedInto === "number" ? o.mergedInto : undefined,
      };
    }
    out.clusters = clusters;
  }
  const works = items(obj.works);
  if (works) out.works = works;
  const quotes = items(obj.quotes);
  if (quotes) out.quotes = quotes;
  if (obj.matrix !== null && typeof obj.matrix === "object") {
    const m = obj.matrix as Record<string, unknown>;
    const matrix: MatrixCuration = {};
    if (Array.isArray(m.hiddenRows)) {
      matrix.hiddenRows = m.hiddenRows.filter((v): v is string => typeof v === "string");
    }
    if (Array.isArray(m.hiddenCols)) {
      matrix.hiddenCols = m.hiddenCols.filter((v): v is string => typeof v === "string");
    }
    out.matrix = matrix;
  }
  return out;
}

/** Stable key for a quote: its source URL and the verbatim sentence. */
export function quoteKey(url: string, quote: string): string {
  return `${url}::${quote}`;
}

/** The effective cluster of one paper: the merge target chain end, or the
 * paper's own cluster. A visited set stops cycles at the first repeat. */
export function mergedTarget(clusterId: number, curation: Curation): number {
  let current = clusterId;
  const visited = new Set<number>([clusterId]);
  for (let hops = 0; hops < 8; hops++) {
    const entry = curation.clusters?.[String(current)];
    if (!entry || typeof entry.mergedInto !== "number") break;
    const next = entry.mergedInto;
    if (next === current || visited.has(next)) break;
    visited.add(next);
    current = next;
  }
  return current;
}

function median(values: number[]): number {
  if (values.length === 0) return 0.5;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

export type EffectiveCluster = {
  id: number;
  label: string;
  /** Centroid of the member papers in the 0..1 projection. */
  x: number;
  y: number;
  n: number;
  inst: number;
  noise: boolean;
  hidden: boolean;
};

/** Clusters after curation: papers folded into merge targets, labels
 * renamed, medians recomputed over the current members. Papers of hidden
 * clusters stay listed here (marked hidden) so the view can offer a
 * restore. */
export function effectiveClusters(
  clusters: Cluster[],
  papers: Paper[],
  curation: Curation,
): EffectiveCluster[] {
  const base = new Map(clusters.map((c) => [c.id, c] as const));
  const groups = new Map<number, Paper[]>();
  for (const p of papers) {
    const target = mergedTarget(p.cluster, curation);
    const list = groups.get(target);
    if (list) list.push(p);
    else groups.set(target, [p]);
  }
  const out: EffectiveCluster[] = [];
  for (const [id, members] of groups) {
    const entry = curation.clusters?.[String(id)];
    const fallback = base.get(id);
    const label = entry?.label ?? fallback?.label ?? `Cluster ${id}`;
    out.push({
      id,
      label,
      x: median(members.map((p) => p.x)),
      y: median(members.map((p) => p.y)),
      n: members.length,
      inst: members.reduce((sum, p) => sum + (p.inst ? 1 : 0), 0),
      noise: fallback?.noise ?? false,
      hidden: entry?.hidden === true,
    });
  }
  return out.sort((a, b) => a.id - b.id);
}

export type GapRules = { min_expected: number; deficit_ratio: number; surplus_ratio: number };

/** The gap verdict from the observed total and the expected count, with
 * live rules (mirrors gaps.verdict in the backend) so the matrix responds
 * before the next build. */
export function verdictFor(
  total: number,
  expected: number | null,
  rules: GapRules,
): "deficit" | "surplus" | "as expected" | "not judged" | null {
  if (expected === null) return null;
  if (expected < rules.min_expected) return "not judged";
  if (total <= expected * rules.deficit_ratio) return "deficit";
  if (total >= expected * rules.surplus_ratio) return "surplus";
  return "as expected";
}
