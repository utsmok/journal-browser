import { describe, expect, it } from "vitest";

import {
  clusterCentroids,
  clusterColor,
  firstSurname,
  hoverTitle,
  networkLabel,
  NO_CLUSTER_COLOR,
  overviewBars,
  pickNetworkNodes,
  restrictEdges,
  truncate,
  yearExtent,
  yearTicks,
} from "@/lib/mapper/results-graph";

const row = (over: {
  work_id: number;
  state?: "core" | "included" | "candidate" | "excluded";
  rank?: number;
  score?: number;
}) => ({
  work_id: over.work_id,
  state: over.state ?? "candidate",
  rank: over.rank ?? over.work_id,
  score: over.score ?? 1,
});

describe("pickNetworkNodes", () => {
  it("keeps the top rows by score and every seed and kept paper", () => {
    const visible = [
      row({ work_id: 1, score: 5 }),
      row({ work_id: 2, score: 9 }),
      row({ work_id: 3, score: 7 }),
    ];
    const all = [
      ...visible,
      row({ work_id: 4, state: "core" }),
      row({ work_id: 5, state: "included", score: 0.1 }),
    ];
    const picked = pickNetworkNodes(visible, all, 2);
    // Top 2 by score plus both selection papers, even the low-scoring one.
    expect([...picked].sort((a, b) => a - b)).toEqual([2, 3, 4, 5]);
  });

  it("breaks score ties by rank", () => {
    const visible = [
      row({ work_id: 7, score: 3, rank: 2 }),
      row({ work_id: 6, score: 3, rank: 1 }),
    ];
    expect(pickNetworkNodes(visible, [], 1)).toEqual(new Set([6]));
  });
});

describe("restrictEdges", () => {
  it("drops edges whose ends are not both drawn", () => {
    const edges: [number, number][] = [
      [1, 2],
      [2, 3],
      [4, 5],
    ];
    expect(restrictEdges(edges, new Set([1, 2, 3]))).toEqual([
      [1, 2],
      [2, 3],
    ]);
  });
});

describe("clusterColor", () => {
  it("gives every cluster a fixed colour and missing ones grey", () => {
    expect(clusterColor(null)).toBe(NO_CLUSTER_COLOR);
    expect(clusterColor(0)).not.toBe(clusterColor(1));
    // Cycles instead of returning undefined.
    expect(clusterColor(99)).toBe(clusterColor(99));
  });
});

describe("firstSurname", () => {
  it("reads surnames from both name orders", () => {
    expect(firstSurname(["Smith, Jane"])).toBe("Smith");
    expect(firstSurname(["Jane Smith"])).toBe("Smith");
    expect(firstSurname(["de la Cruz, Maria"])).toBe("Cruz");
    expect(firstSurname([])).toBe("");
  });
});

describe("networkLabel and hoverTitle", () => {
  it("labels as FirstAuthor Year with a title fallback", () => {
    expect(networkLabel({ title: "A long title", authors: ["Jane Smith"], year: 2021 })).toBe(
      "Smith 2021",
    );
    expect(networkLabel({ title: "Title", authors: [], year: 2021 })).toBe("Title");
  });

  it("truncates long hover titles and keeps the year", () => {
    expect(hoverTitle({ title: "Short", year: 2020 })).toBe("Short (2020)");
    expect(hoverTitle({ title: truncate("abcdefghij".repeat(10), 60), year: null })).toHaveLength(
      60,
    );
  });
});

describe("overviewBars", () => {
  it("counts values with the seed and kept split", () => {
    const bars = overviewBars(
      [
        { state: "core", venue: "A", topic: null, year: 2020, methods: ["keyword"], authors: [] },
        { state: "included", venue: "A", topic: "AI", year: 2020, methods: [], authors: [] },
        { state: "candidate", venue: "B", topic: "AI", year: 2021, methods: [], authors: [] },
      ],
      (r) => [r.venue],
      10,
    );
    expect(bars).toEqual([
      { value: "A", label: "A", count: 2, seeds: 1, kept: 1 },
      { value: "B", label: "B", count: 1, seeds: 0, kept: 0 },
    ]);
  });

  it("collects several values per row and respects the limit", () => {
    const bars = overviewBars(
      [
        {
          state: "candidate",
          venue: null,
          topic: null,
          year: null,
          methods: [],
          authors: ["A", "B"],
        },
        { state: "candidate", venue: null, topic: null, year: null, methods: [], authors: ["A"] },
        { state: "candidate", venue: null, topic: null, year: null, methods: [], authors: ["C"] },
      ],
      (r) => r.authors,
      2,
    );
    // Limit 2 keeps A (2 rows), then B wins the count tie alphabetically.
    expect(bars.map((bar) => bar.value)).toEqual(["A", "B"]);
    expect(bars[0].count).toBe(2);
  });
});

describe("clusterCentroids", () => {
  it("averages the placed rows of each group and skips unplaced rows", () => {
    const centroids = clusterCentroids([
      { cluster: 0, x: 0, y: 1 },
      { cluster: 0, x: 1, y: 1 },
      { cluster: 1, x: 0.5, y: 0.5 },
      { cluster: null, x: 0.1, y: 0.1 },
      { cluster: 1, x: null, y: null },
    ]);
    expect(centroids.get(0)).toEqual({ x: 0.5, y: 1, count: 2 });
    expect(centroids.get(1)).toEqual({ x: 0.5, y: 0.5, count: 1 });
    expect(centroids.size).toBe(2);
  });
});

describe("yearTicks and yearExtent", () => {
  it("picks a tick step that keeps the axis readable", () => {
    expect(yearTicks(2000, 2026)).toContain(2005);
    expect(yearTicks(2000, 2026)[0]).toBe(2000);
    expect(yearTicks(2019, 2026)).toEqual([2019, 2020, 2021, 2022, 2023, 2024, 2025, 2026]);
    expect(yearTicks(2020, 2020)).toEqual([2020]);
  });

  it("pads a single-year extent", () => {
    expect(yearExtent([2021])).toEqual([2018, 2024]);
    expect(yearExtent([1990, 2020])).toEqual([1990, 2020]);
  });
});
