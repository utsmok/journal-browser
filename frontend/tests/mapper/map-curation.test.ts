import { describe, expect, it } from "vitest";

import type { Cluster, Paper } from "@/components/mapper/map/types";
import {
  effectiveClusters,
  emptyCuration,
  mergedTarget,
  quoteKey,
  readCuration,
  verdictFor,
} from "@/lib/mapper/curation";

function paper(id: string, cluster: number, x = 0.5, y = 0.5, inst = false): Paper {
  return {
    id,
    work_id: id,
    doi: null,
    title: `Paper ${id}`,
    year: 2024,
    cites: 1,
    venue: null,
    authors: "",
    inst,
    instPeople: [],
    instGroups: [],
    topic: null,
    abstract: null,
    methods: [],
    targets: [],
    probes: [],
    refs: [],
    x,
    y,
    cluster,
  };
}

function cluster(id: number, label: string, noise = false): Cluster {
  return { id, label, terms: [], x: 0.5, y: 0.5, n: 2, inst: 0, noise };
}

describe("readCuration", () => {
  it("keeps known sections and drops unknown shapes", () => {
    const c = readCuration({
      clusters: { "3": { label: "Blood pumps", hidden: true }, bad: 4 },
      works: { "12": { starred: true } },
      matrix: { hiddenRows: ["vitro"], hiddenCols: ["lvad", 5] },
      nonsense: "x",
    });
    expect(c.clusters?.["3"]).toEqual({ label: "Blood pumps", hidden: true });
    expect(c.clusters?.bad).toBeUndefined();
    expect(c.works?.["12"]?.starred).toBe(true);
    expect(c.matrix?.hiddenRows).toEqual(["vitro"]);
    expect(c.matrix?.hiddenCols).toEqual(["lvad"]);
  });

  it("tolerates null, junk and empty input", () => {
    expect(readCuration(null)).toEqual(emptyCuration());
    expect(readCuration("junk")).toEqual(emptyCuration());
    expect(readCuration({ works: [] })).toEqual(emptyCuration());
  });
});

describe("effectiveClusters", () => {
  const clusters = [cluster(1, "Pumps"), cluster(2, "Valves"), cluster(3, "Noise", true)];
  const papers = [
    paper("a", 1, 0.2, 0.4),
    paper("b", 1, 0.4, 0.6),
    paper("c", 2, 0.8, 0.2, true),
    paper("d", 3, 0.1, 0.9),
  ];

  it("passes clusters through when nothing is curated", () => {
    const out = effectiveClusters(clusters, papers, {});
    expect(out.map((c) => [c.id, c.label, c.n])).toEqual([
      [1, "Pumps", 2],
      [2, "Valves", 1],
      [3, "Noise", 1],
    ]);
  });

  it("applies renames", () => {
    const out = effectiveClusters(clusters, papers, {
      clusters: { "1": { label: "Blood pumps" } },
    });
    expect(out.find((c) => c.id === 1)?.label).toBe("Blood pumps");
  });

  it("folds a merged cluster into its target and recomputes the median centroid", () => {
    const out = effectiveClusters(clusters, papers, {
      clusters: { "2": { mergedInto: 1 } },
    });
    expect(out.map((c) => c.id)).toEqual([1, 3]);
    const merged = out.find((c) => c.id === 1);
    expect(merged?.n).toBe(3);
    expect(merged?.inst).toBe(1);
    // Median of [0.2, 0.4, 0.8], the same rule the backend uses.
    expect(merged?.x).toBeCloseTo(0.4);
    expect(merged?.noise).toBe(false);
  });

  it("marks hidden clusters and keeps their papers countable", () => {
    const out = effectiveClusters(clusters, papers, {
      clusters: { "1": { hidden: true } },
    });
    expect(out.find((c) => c.id === 1)?.hidden).toBe(true);
    expect(out.find((c) => c.id === 1)?.n).toBe(2);
  });

  it("resolves merge chains and stops on cycles", () => {
    expect(mergedTarget(2, { clusters: { "2": { mergedInto: 1 } } })).toBe(1);
    expect(mergedTarget(1, { clusters: { "1": { mergedInto: 2 }, "2": { mergedInto: 1 } } })).toBe(
      2,
    );
  });
});

describe("verdictFor", () => {
  const rules = { min_expected: 5, deficit_ratio: 0.5, surplus_ratio: 2 };
  it("mirrors the backend judge", () => {
    expect(verdictFor(4, 10, rules)).toBe("deficit");
    expect(verdictFor(20, 10, rules)).toBe("surplus");
    expect(verdictFor(8, 10, rules)).toBe("as expected");
    expect(verdictFor(0, 4, rules)).toBe("not judged");
    expect(verdictFor(0, null, rules)).toBe(null);
  });
});

describe("quoteKey", () => {
  it("keys on url and sentence", () => {
    expect(quoteKey("https://a", "few studies")).toBe("https://a::few studies");
    expect(quoteKey("https://a", "other")).not.toBe(quoteKey("https://a", "few studies"));
  });
});
