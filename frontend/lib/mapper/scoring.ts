/**
 * Explorer scoring, computed in the browser from the per-score features
 * the backend returns (DESIGN.md, "Network explorer"). Every number
 * maps to one table column; no score is a black box.
 *
 * - Link count (PUREsuggest): s = (o + i) x 2^b with b the number of
 *   boost keywords in the title, minus the exclusion penalty (the share
 *   of the candidate's links that point at excluded papers).
 * - Co-citation (Salton) and coupling (Adamic/Adar) arrive as features.
 * - Similarity is the cosine against the Rocchio vector.
 * - Combined: the mean of each metric's rank position.
 * - Recency: the Oignon dual path; each candidate sits in a cohort
 *   (recent = within the last three years) and is ranked within it.
 */

import { readTree } from "@/lib/mapper/query-tree";

export type Feature = {
  out_links: number;
  in_links: number;
  cocitation: number;
  coupling: number;
  similarity: number | null;
  excluded_share: number;
  year: number | null;
};

export type Band = "recent" | "foundational" | "unknown";

export type Scores = {
  linkCount: number;
  cocitation: number;
  coupling: number;
  similarity: number | null;
  combined: number | null;
  band: Band;
  bandRank: number | null;
};

export type Scoreable = { title: string; features: Feature };
export type Scored<T extends Scoreable> = T & { scores: Scores };

export type SortKey = "linkCount" | "cocitation" | "coupling" | "similarity" | "combined";

/** Candidates inside the most recent this many years form the "recent"
 * cohort; the rest are "foundational" (the Oignon dual path). */
export const RECENT_WINDOW_YEARS = 3;

/** One boost keyword hit per alternative ("alpha|beta" counts once). */
export function boostCount(title: string, boosts: string[]): number {
  const normalized = title.toLowerCase();
  return boosts.filter((boost) => {
    for (const alternative of boost.split("|")) {
      const needle = alternative.trim().toLowerCase();
      if (needle && normalized.includes(needle)) return true;
    }
    return false;
  }).length;
}

export function linkCount(feature: Feature, title: string, boosts: string[]): number {
  const raw = (feature.out_links + feature.in_links) * Math.pow(2, boostCount(title, boosts));
  // Links that come mostly from excluded papers lose rank.
  return raw * (1 - feature.excluded_share);
}

/** Boost keywords for the link score: one per enabled query concept,
 * its enabled terms joined as alternatives ("a|b" counts once). Both
 * the explorer table and the inspector score from this list. */
export function explorerBoosts(rawTree: unknown): string[] {
  const tree = readTree(rawTree);
  return tree.concepts
    .filter((concept) => concept.enabled)
    .map((concept) =>
      concept.terms
        .filter((term) => term.enabled)
        .map((term) => term.text.trim())
        .filter(Boolean)
        .join("|"),
    )
    .filter((boost) => boost);
}

export function bandOf(year: number | null, currentYear: number): Band {
  if (year == null) return "unknown";
  return year >= currentYear - RECENT_WINDOW_YEARS + 1 ? "recent" : "foundational";
}

/** Higher is better: position 0 is the best of the metric. */
function ranks(values: number[]): number[] {
  const order = values.map((value, index) => ({ value, index })).sort((a, b) => b.value - a.value);
  const out = new Array<number>(values.length).fill(0);
  order.forEach((entry, position) => {
    out[entry.index] = position;
  });
  return out;
}

export function scoreCandidates<T extends Scoreable>(
  rows: T[],
  boosts: string[],
  currentYear: number,
): Scored<T>[] {
  const scored = rows.map((row) => {
    const link = linkCount(row.features, row.title, boosts);
    const scores: Scores = {
      linkCount: link,
      cocitation: row.features.cocitation,
      coupling: row.features.coupling,
      similarity: row.features.similarity,
      combined: null,
      band: bandOf(row.features.year, currentYear),
      bandRank: null,
    };
    return {
      ...row,
      scores,
    };
  });

  // Combined: the mean rank over the four metrics (a null similarity
  // drops out of the mean).
  const linkRanks = ranks(scored.map((row) => row.scores.linkCount));
  const cocitationRanks = ranks(scored.map((row) => row.scores.cocitation));
  const couplingRanks = ranks(scored.map((row) => row.scores.coupling));
  const similarityValues = scored.map((row) => row.scores.similarity ?? Number.NaN);
  const similarityRanks = ranks(
    similarityValues.map((value) => (Number.isNaN(value) ? -1 : value)),
  );
  scored.forEach((row, index) => {
    const parts = [linkRanks[index], cocitationRanks[index], couplingRanks[index]];
    if (!Number.isNaN(similarityValues[index])) {
      parts.push(similarityRanks[index]);
    }
    const n = scored.length;
    row.scores.combined =
      n > 1 ? parts.reduce((sum, rank) => sum + rank / (n - 1), 0) / parts.length : null;
  });

  // Cohort ranks within each band, by link count.
  for (const band of ["recent", "foundational"] as const) {
    const members = scored
      .map((row, index) => ({ row, index }))
      .filter(({ row }) => row.scores.band === band)
      .sort((a, b) => b.row.scores.linkCount - a.row.scores.linkCount);
    members.forEach(({ row }, position) => {
      row.scores.bandRank = position;
    });
  }
  return scored;
}

export function sortCandidates<T extends Scoreable>(rows: Scored<T>[], key: SortKey): Scored<T>[] {
  const value = (row: Scored<T>): number => {
    switch (key) {
      case "linkCount":
        return row.scores.linkCount;
      case "cocitation":
        return row.scores.cocitation;
      case "coupling":
        return row.scores.coupling;
      case "similarity":
        return row.scores.similarity ?? -1;
      case "combined":
        // Combined is a mean of ranks, so lower is better; invert it for
        // one shared descending sort.
        return row.scores.combined == null ? -1 : 1 - row.scores.combined;
    }
  };
  return [...rows].sort((a, b) => value(b) - value(a));
}

/**
 * Wohlin's saturation signal: the newest round added no included papers,
 * so the explorer suggests stopping. Reports saturation, not recall.
 */
export function suggestStopping(rounds: { new_includes: number }[]): boolean {
  const last = rounds[rounds.length - 1];
  return rounds.length > 0 && last.new_includes === 0;
}

/**
 * Per-round new-include counts, oldest round first: the bottom bar's
 * round breakdown (DESIGN.md 314-315). The rows come from the explorer
 * (`rounds` on GET /projects/{id}/explore/rounds).
 */
export function newIncludesPerRound(
  rounds: { round: number; new_includes: number }[],
): { round: number; new_includes: number }[] {
  return [...rounds].sort((a, b) => a.round - b.round);
}
