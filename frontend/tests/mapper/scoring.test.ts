import { describe, expect, it } from "vitest";

import {
  bandOf,
  linkCount,
  newIncludesPerRound,
  scoreCandidates,
  sortCandidates,
  suggestStopping,
  type Feature,
  type Scoreable,
} from "@/lib/mapper/scoring";

const feature = (over: Partial<Feature> = {}): Feature => ({
  out_links: 0,
  in_links: 0,
  cocitation: 0,
  coupling: 0,
  similarity: null,
  excluded_share: 0,
  year: null,
  ...over,
});

type ScoreRow = Scoreable & { work_id: string };

const row = (id: string, title: string, over: Partial<Feature>): ScoreRow => ({
  title,
  features: feature(over),
  work_id: id,
});

describe("linkCount", () => {
  it("doubles per boost keyword hit in the title", () => {
    const f = feature({ out_links: 3, in_links: 4 });
    expect(linkCount(f, "CRISPR screens in cancer", [])).toBe(7);
    expect(linkCount(f, "CRISPR screens in cancer", ["crispr|cas9", "immune"])).toBe(14);
    expect(linkCount(f, "CRISPR Cas9 screens", ["crispr|cas9"])).toBe(14);
  });

  it("penalizes links that point at excluded papers", () => {
    const f = feature({ out_links: 3, in_links: 5, excluded_share: 0.5 });
    expect(linkCount(f, "any title", [])).toBe(4);
  });
});

describe("bandOf", () => {
  it("splits recent (last three years) from foundational", () => {
    expect(bandOf(2026, 2026)).toBe("recent");
    expect(bandOf(2024, 2026)).toBe("recent");
    expect(bandOf(2023, 2026)).toBe("foundational");
    expect(bandOf(null, 2026)).toBe("unknown");
  });
});

describe("scoreCandidates", () => {
  it("ranks within cohort bands by link count", () => {
    const scored = scoreCandidates(
      [
        row("a", "old strong", { year: 2015, out_links: 5 }),
        row("b", "old weak", { year: 2018, out_links: 2 }),
        row("c", "new strong", { year: 2026, out_links: 4 }),
        row("d", "new weak", { year: 2025, out_links: 1 }),
      ],
      [],
      2026,
    );
    const byId = new Map(scored.map((entry) => [entry.work_id, entry]));
    expect(byId.get("a")?.scores.band).toBe("foundational");
    expect(byId.get("a")?.scores.bandRank).toBe(0);
    expect(byId.get("b")?.scores.bandRank).toBe(1);
    expect(byId.get("c")?.scores.bandRank).toBe(0);
    expect(byId.get("d")?.scores.bandRank).toBe(1);
  });

  it("computes the combined rank as the mean of metric ranks", () => {
    const scored = scoreCandidates(
      [
        row("best", "a", {
          out_links: 5,
          in_links: 5,
          cocitation: 1,
          coupling: 1,
          similarity: 0.9,
        }),
        row("mid", "b", {
          out_links: 3,
          in_links: 2,
          cocitation: 0.5,
          coupling: 0.5,
          similarity: 0.5,
        }),
        row("worst", "c", {
          out_links: 1,
          in_links: 0,
          cocitation: 0,
          coupling: 0,
          similarity: 0.1,
        }),
      ],
      [],
      2026,
    );
    const byId = new Map(scored.map((entry) => [entry.work_id, entry]));
    // Best is rank 0 in every metric -> combined 0; worst -> 1.
    expect(byId.get("best")?.scores.combined).toBeCloseTo(0, 5);
    expect(byId.get("worst")?.scores.combined).toBeCloseTo(1, 5);
  });

  it("drops a null similarity out of the combined mean", () => {
    const scored = scoreCandidates(
      [
        row("one", "a", { out_links: 5, similarity: null }),
        row("two", "b", { out_links: 1, similarity: 0.2 }),
      ],
      [],
      2026,
    );
    const byId = new Map(scored.map((entry) => [entry.work_id, entry]));
    const one = byId.get("one");
    const two = byId.get("two");
    // "one" ranks first (rank 0) in link count, cocitation and coupling
    // (ties break by row order); its null similarity drops out of the
    // mean. "two" ranks last in those three and first in similarity:
    // (1 + 1 + 1 + 0) / 4.
    expect(one?.scores.combined).toBeCloseTo(0, 5);
    expect(two?.scores.combined).toBeCloseTo(0.75, 5);
  });

  it("handles the single-candidate edge case", () => {
    const scored = scoreCandidates([row("solo", "a", { out_links: 1 })], [], 2026);
    expect(scored[0]?.scores.combined).toBeNull();
    expect(scored[0]?.scores.bandRank).toBeNull();
  });
});

describe("sortCandidates", () => {
  it("sorts descending by the chosen key", () => {
    const scored = scoreCandidates(
      [
        row("low", "a", { out_links: 1, cocitation: 0.2 }),
        row("high", "b", { out_links: 9, cocitation: 0.8 }),
      ],
      [],
      2026,
    );
    expect(sortCandidates(scored, "linkCount")[0]?.work_id).toBe("high");
    expect(sortCandidates(scored, "cocitation")[0]?.work_id).toBe("high");
    // Combined: lower is better.
    expect(sortCandidates(scored, "combined")[0]?.work_id).toBe("high");
  });
});

describe("suggestStopping", () => {
  it("signals saturation when the last round added no includes", () => {
    expect(suggestStopping([])).toBe(false);
    expect(suggestStopping([{ new_includes: 3 }])).toBe(false);
    expect(suggestStopping([{ new_includes: 3 }, { new_includes: 0 }])).toBe(true);
  });
});

describe("newIncludesPerRound", () => {
  it("returns the rows oldest round first, whatever order they arrive in", () => {
    expect(newIncludesPerRound([])).toEqual([]);
    const out = newIncludesPerRound([
      { round: 3, new_includes: 0 },
      { round: 1, new_includes: 5 },
      { round: 2, new_includes: 2 },
    ]);
    expect(out.map((row) => row.round)).toEqual([1, 2, 3]);
    expect(out.map((row) => row.new_includes)).toEqual([5, 2, 0]);
    // The input is copied, not mutated.
    expect(
      newIncludesPerRound([
        { round: 2, new_includes: 1 },
        { round: 1, new_includes: 1 },
      ]),
    ).toHaveLength(2);
  });
});
