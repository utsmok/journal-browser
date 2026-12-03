import { describe, expect, it } from "vitest";

import { computeScenario, type ScenarioRow } from "@/components/cited/scenario-tab";

function row(
  id: string | null,
  name: string | null,
  references: number,
  needs: number,
  deal: ScenarioRow["deal"] = null,
  uncovered = deal ? 0 : needs,
): ScenarioRow {
  return {
    publisher_id: id,
    publisher_name: name,
    references,
    needs_access: needs,
    needs_access_uncovered: uncovered,
    in_deal: 0,
    deal,
  };
}

/** 250 references, 100 needs access. By needs access: P1 50, P2 30,
 * P3 10 (40 refs), P4 10 (20 refs), unknown 0. P1 sits under Deal A. */
const rows: ScenarioRow[] = [
  row("P1", "Alpha", 100, 50, { id: 1, name: "Deal A", end_year: 2027 }),
  row("P2", "Beta", 60, 30),
  row("P3", "Gamma", 40, 10),
  row("P4", "Delta", 20, 10),
  row(null, null, 30, 0),
];

describe("computeScenario", () => {
  it("sums the whole filter set", () => {
    const s = computeScenario(rows, []);
    expect(s.publishers).toBe(5);
    expect(s.references).toBe(250);
    expect(s.needs).toBe(100);
    expect(s.pickedCount).toBe(0);
    expect(s.pickedNeeds).toBe(0);
    expect(s.pickedNeedsShare).toBe(0);
    expect(s.openNeeds).toBe(50); // P1 is under Deal A and drops out
    expect(s.sizeRank).toBe(0);
  });

  it("excludes the unknown row and no-publisher bundle from the Pareto curve", () => {
    const s = computeScenario(rows, []);
    expect(s.pareto.map((p) => p.share)).toEqual([0.5, 0.8, 0.9, 1.0]);
    expect(s.pareto.map((p) => p.n)).toEqual([1, 2, 3, 4]);
  });

  it("covers one picked publisher", () => {
    const s = computeScenario(rows, ["P2"]);
    expect(s.pickedCount).toBe(1);
    expect(s.pickedReferences).toBe(60);
    expect(s.pickedReferencesShare).toBeCloseTo(0.24, 10);
    expect(s.pickedNeeds).toBe(30);
    expect(s.pickedNeedsShare).toBeCloseTo(0.3, 10);
    expect(s.pickedWithDeal).toBe(0);
    // One publisher by size already reaches 30%.
    expect(s.sizeRank).toBe(1);
    // P2 has no deal: it covers 30 of the 50 open needs.
    expect(s.openNeeds).toBe(50);
    expect(s.openPickedNeeds).toBe(30);
    expect(s.openPickedNeedsShare).toBeCloseTo(0.6, 10);
  });

  it("reports a picked publisher that already sits under a deal", () => {
    const s = computeScenario(rows, ["P1"]);
    expect(s.pickedNeeds).toBe(50);
    expect(s.pickedNeedsShare).toBeCloseTo(0.5, 10);
    expect(s.pickedWithDeal).toBe(1);
    expect(s.openPickedNeeds).toBe(0);
    expect(s.openPickedNeedsShare).toBe(0);
  });

  it("reaches a large pick at its position on the curve", () => {
    const s = computeScenario(rows, ["P1", "P2"]);
    expect(s.pickedNeedsShare).toBeCloseTo(0.8, 10);
    // The cumulative curve passes 80% exactly at the second publisher.
    expect(s.sizeRank).toBe(2);
    expect(s.openPickedNeedsShare).toBeCloseTo(0.6, 10);
  });

  it("counts a small pick against the largest publisher", () => {
    const s = computeScenario(rows, ["P3"]);
    expect(s.pickedNeedsShare).toBeCloseTo(0.1, 10);
    expect(s.sizeRank).toBe(1);
  });

  it("ignores picked ids that are not in the filter set", () => {
    const s = computeScenario(rows, ["PX"]);
    expect(s.pickedCount).toBe(0);
    expect(s.pickedNeedsShare).toBe(0);
    expect(s.sizeRank).toBe(0);
  });

  it("never counts the no-publisher bundle or the unknown publisher as picked", () => {
    const withBundle: ScenarioRow[] = [
      ...rows,
      row("no-publisher", null, 10, 5),
      row("none", null, 5, 5),
    ];
    const s = computeScenario(withBundle, ["no-publisher", "none"]);
    expect(s.pickedCount).toBe(0);
    expect(s.pickedNeeds).toBe(0);
    expect(s.pickedNeedsShare).toBe(0);
    // Both rows stay in the totals, while staying out of the Pareto curve.
    expect(s.references).toBe(265);
    expect(s.needs).toBe(110);
    expect(s.pareto).toHaveLength(4);
  });

  it("uses exact needs_access_uncovered for partial-deal publishers", () => {
    const partialRows: ScenarioRow[] = [
      {
        publisher_id: "P1",
        publisher_name: "Alpha",
        references: 100,
        needs_access: 40,
        needs_access_uncovered: 22,
        in_deal: 60,
        deal: { id: 1, name: "Partial Deal", end_year: 2027 },
      },
      row("P2", "Beta", 100, 60),
    ];
    const s = computeScenario(partialRows, ["P1"]);
    // Exact uncovered counts: 22 on P1 + 60 on P2 = 82 (not 40*(1-0.6)=16).
    expect(s.openNeeds).toBe(82);
    expect(s.openPickedNeeds).toBe(22);
    expect(s.openPickedNeedsShare).toBeCloseTo(22 / 82, 10);
  });

  it("returns zeros without NaN for an empty list", () => {
    const s = computeScenario([], ["P1"]);
    expect(s.publishers).toBe(0);
    expect(s.needs).toBe(0);
    expect(s.pareto).toEqual([]);
    expect(s.pickedNeedsShare).toBe(0);
    expect(s.openPickedNeedsShare).toBe(0);
    expect(s.sizeRank).toBe(0);
  });

  it("returns zero shares when no reference needs access", () => {
    const s = computeScenario([row("P1", "Alpha", 10, 0), row("P2", "Beta", 5, 0)], ["P2"]);
    expect(s.needs).toBe(0);
    expect(s.pareto).toEqual([
      { n: 1, share: 0 },
      { n: 2, share: 0 },
    ]);
    expect(s.pickedNeedsShare).toBe(0);
    expect(s.sizeRank).toBe(0);
  });
});
