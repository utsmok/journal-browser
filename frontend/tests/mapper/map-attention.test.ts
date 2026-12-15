import { describe, expect, it } from "vitest";

import { isBenchRow, largestBenchDeficit, verdictLabel } from "@/components/mapper/map/attention";
import { buildMatrixSvg } from "@/components/mapper/map/matrix-image";
import type { Cell, Method, Target } from "@/components/mapper/map/types";

const cell = (
  m: string,
  t: string,
  total: number,
  expected: number | null,
  verdict: Cell["verdict"],
  gap = false,
): Cell => ({
  m,
  t,
  total,
  inst: null,
  modifier: null,
  modifier_inst: null,
  years: {},
  top: [],
  expected,
  verdict,
  gap,
  key: `${m}|${t}`,
});

const method = (id: string, abstraction: string): Method => ({ id, abstraction }) as Method;
const target = (id: string): Target => ({ id }) as Target;

describe("verdictLabel", () => {
  it("names a gap, a deficit, and both when they coincide", () => {
    expect(verdictLabel(cell("invitro", "pump", 0, null, null, true), false)).toBe("gap");
    expect(verdictLabel(cell("model", "graft", 12, 159, "deficit"), false)).toBe("deficit");
    expect(verdictLabel(cell("bench", "pump2", 1, 30, "deficit", true), false)).toBe(
      "gap and deficit",
    );
    expect(verdictLabel(cell("theory", "pump", 9, null, "not judged"), false)).toBe("not judged");
    expect(verdictLabel(cell("clinical", "pump", 8331, null, null), false)).toBe("");
  });

  it("drops the gap mark when the cell's gap was dismissed", () => {
    expect(verdictLabel(cell("bench", "pump2", 1, 30, "deficit", true), true)).toBe("deficit");
    expect(verdictLabel(cell("invitro", "pump", 0, null, null, true), true)).toBe("");
  });
});

describe("isBenchRow and largestBenchDeficit", () => {
  it("bench rows are the in vitro and ex vivo approaches", () => {
    expect(isBenchRow("in vitro")).toBe(true);
    expect(isBenchRow("ex vivo")).toBe(true);
    expect(isBenchRow("clinical")).toBe(false);
  });

  it("picks the bench deficit with the most missing papers and skips other rows", () => {
    const methods = [
      method("invivo", "in vivo"),
      method("model", "in vitro"),
      method("exvivo", "ex vivo"),
    ];
    const targets = [target("pump"), target("graft")];
    const cells = [
      cell("invivo", "pump", 913, 2160, "surplus"),
      cell("model", "pump", 32, 130, "deficit"),
      cell("model", "graft", 84, 499, "deficit"),
      cell("exvivo", "graft", 46, 207, "deficit", true),
    ];
    const best = largestBenchDeficit(methods, targets, cells);
    expect(best?.method.id).toBe("model");
    expect(best?.target.id).toBe("graft");
    // Only deficits count; a gap flag alone on an in vivo row never wins.
    const gapOnly = largestBenchDeficit(methods, targets, [cells[0], cells[3]]);
    expect(gapOnly?.cell.key).toBe("exvivo|graft");
    expect(largestBenchDeficit([], targets, cells)).toBeNull();
  });
});

describe("buildMatrixSvg", () => {
  it("renders one row per approach with totals, labels and the gap frame", () => {
    const methods = [
      {
        id: "vitro",
        label: "In vitro",
        short: "In vitro",
        abstraction: "in vitro",
        query: "",
        all_total: 10,
        total: 5,
        years: { "2020": 3, "2021": 2 },
        inst_total: 1,
        openalex_ids: [],
        scale: null,
        notes: null,
        measured: {},
      } as Method,
    ];
    const targets = [
      {
        id: "t1",
        label: 'Pump & "loop"',
        kind: "device",
        query: "",
        total: 2,
        years: {},
        inst_total: null,
      } as Target,
    ];
    const cells = [cell("vitro", "t1", 3, 40, "deficit", true)];
    const svg = buildMatrixSvg(methods, targets, cells, new Set());
    expect(svg.startsWith("<svg")).toBe(true);
    expect(svg).toContain("In vitro");
    expect(svg).toContain("&amp;"); // label escaping
    expect(svg).toContain("&quot;");
    expect(svg).toContain(">3</text>");
    expect(svg).toContain("deficit");
    expect(svg).toContain("stroke-dasharray"); // gap frame
    // Dismissing the gap removes the dashed frame but keeps the count.
    const dismissed = buildMatrixSvg(methods, targets, cells, new Set(["vitro|t1"]));
    expect(dismissed).not.toContain("stroke-dasharray");
  });
});
