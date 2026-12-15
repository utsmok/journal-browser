import { describe, expect, it } from "vitest";

import {
  WARM_LAYOUT_ITERATIONS,
  loadGraphLayout,
  pickedGraphEdges,
  pickedGraphNodes,
  saveGraphLayout,
} from "@/lib/mapper/explorer-graph";
import type { GraphCandidate } from "@/lib/mapper/explorer-graph";
import { scoreCandidates, type Feature, type Scoreable } from "@/lib/mapper/scoring";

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

const candidate = (work_id: number, over: Partial<Feature>): GraphCandidate => {
  const row: Scoreable & { work_id: number; state: GraphCandidate["state"] } = {
    work_id,
    state: "candidate",
    title: `Paper ${work_id}`,
    features: feature(over),
  };
  return scoreCandidates([row], [], 2026)[0] as GraphCandidate;
};

describe("pickedGraphNodes", () => {
  it("keeps every selection paper regardless of the cap", () => {
    const picked = pickedGraphNodes([1, 2], [], 2);
    expect([...picked].sort()).toEqual([1, 2]);
  });

  it("fills the remaining budget with the best-ranked candidates", () => {
    const candidates = [
      candidate(10, { out_links: 1 }), // link 1
      candidate(11, { out_links: 4 }), // link 4
      candidate(12, { out_links: 2 }), // link 2
    ];
    const picked = pickedGraphNodes([1], candidates, 3);
    expect(picked.has(1)).toBe(true);
    expect(picked.has(11)).toBe(true); // best rank fills first
    expect(picked.has(12)).toBe(true);
    expect(picked.has(10)).toBe(false); // over the cap
  });

  it("ranks candidates without a combined score last", () => {
    const alone = candidate(20, { out_links: 1 });
    alone.scores.combined = null;
    const ranked = candidate(21, { out_links: 3 });
    const picked = pickedGraphNodes([], [alone, ranked], 1);
    expect(picked.has(21)).toBe(true);
    expect(picked.has(20)).toBe(false);
  });

  it("ties on combined rank fall back to the link count", () => {
    const a = candidate(30, { out_links: 1 });
    const b = candidate(31, { out_links: 5 });
    a.scores.combined = 0.5;
    b.scores.combined = 0.5;
    const picked = pickedGraphNodes([], [a, b], 1);
    expect(picked.has(31)).toBe(true);
  });
});

describe("pickedGraphEdges", () => {
  const picked = new Set([1, 2, 3]);

  it("keeps edges whose ends are both drawn", () => {
    expect(pickedGraphEdges([[1, 2]], picked)).toEqual([[1, 2]]);
  });

  it("drops edges with a missing end and self loops", () => {
    expect(
      pickedGraphEdges(
        [
          [1, 99],
          [2, 2],
        ],
        picked,
      ),
    ).toEqual([]);
  });

  it("normalizes direction and deduplicates", () => {
    expect(
      pickedGraphEdges(
        [
          [3, 1],
          [1, 3],
        ],
        picked,
      ),
    ).toEqual([[1, 3]]);
  });
});

describe("graph layout persistence", () => {
  it("warm iterations are far below the cold layout", () => {
    expect(WARM_LAYOUT_ITERATIONS).toBeLessThan(80);
  });

  it("saves and reloads positions per project, dropping junk entries", () => {
    saveGraphLayout("p-lay", { "11": { x: 1.5, y: -2 }, "12": { x: "bad" } } as never);
    expect(loadGraphLayout("p-lay")).toEqual({ "11": { x: 1.5, y: -2 } });
    // A different project has its own (empty) layout.
    expect(loadGraphLayout("p-other")).toEqual({});
  });

  it("treats unreadable stored data as no layout", () => {
    window.localStorage.setItem("mapper.explore-layout.p-broken", "{not json");
    expect(loadGraphLayout("p-broken")).toEqual({});
    window.localStorage.setItem("mapper.explore-layout.p-null", JSON.stringify(null));
    expect(loadGraphLayout("p-null")).toEqual({});
  });
});
