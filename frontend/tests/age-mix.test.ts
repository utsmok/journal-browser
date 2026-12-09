import { describe, expect, it } from "vitest";

import { ageMixRows } from "@/components/cited/age-mix";

function heatmap(overrides: Partial<Parameters<typeof ageMixRows>[0]> = {}) {
  return {
    x_years: [1990, 1991],
    y_years: [2024, 2025],
    // [citing 2024: 1990->3, 1991->0], [citing 2025: 1990->1, 1991->1]
    cells: [
      [3, 0],
      [1, 1],
    ],
    earlier: [0, 2],
    ...overrides,
  };
}

describe("ageMixRows", () => {
  it("buckets by citing year minus publication year", () => {
    const rows = ageMixRows(heatmap());
    expect(rows[0]).toMatchObject({ citingYear: 2024, total: 3, median: 34 });
    // 2024 - 1990 = 34 -> "21+"; 2025 - 1990 = 35 and 2025 - 1991 = 34.
    expect(rows[0].shares["21+"]).toBe(100);
    expect(rows[1].total).toBe(4);
    expect(rows[1].shares["21+"]).toBe(100);
  });

  it("counts references published before the first column in the oldest bucket", () => {
    const rows = ageMixRows(
      heatmap({
        cells: [
          [3, 0],
          [1, 1],
        ],
        earlier: [1, 0],
      }),
    );
    expect(rows[0].total).toBe(4);
    expect(rows[0].shares["21+"]).toBe(100);
  });

  it("puts negative ages in their own bucket", () => {
    const rows = ageMixRows(
      heatmap({
        x_years: [1990, 2030],
        y_years: [2024],
        cells: [[1, 1]],
        earlier: [0],
      }),
    );
    // 2024 - 2030 = -6 -> "under 0"; 2024 - 1990 = 34 -> "21 or more".
    expect(rows[0].shares.under0).toBe(50);
    expect(rows[0].shares["21+"]).toBe(50);
  });

  it("computes the median as the first age reaching half of the row", () => {
    // ages 0 (x2) and 2 (x2): cumulative passes 2 at age 0 -> median 0.
    const rows = ageMixRows(
      heatmap({
        x_years: [2022, 2023, 2024, 2025],
        y_years: [2024],
        cells: [[2, 0, 2, 0]],
        earlier: [0],
      }),
    );
    expect(rows[0]).toMatchObject({ total: 4, median: 0 });
    expect(rows[0].shares["0-1"]).toBeCloseTo(50);
    expect(rows[0].shares["2-5"]).toBeCloseTo(50);
  });

  it("returns a null median and zero shares for an empty row", () => {
    const rows = ageMixRows(
      heatmap({
        cells: [
          [0, 0],
          [0, 0],
        ],
        earlier: [0, 0],
      }),
    );
    expect(rows[0]).toMatchObject({ total: 0, median: null });
    expect(Object.values(rows[0].shares)).toEqual([0, 0, 0, 0, 0, 0, 0]);
  });

  it("uses the imputed pre-column age for the median once it reaches 21", () => {
    // One pre-1990 reference for citing 2010: imputed age 21 -> median 21.
    const rows = ageMixRows(
      heatmap({
        x_years: [1990],
        y_years: [2010],
        cells: [[0]],
        earlier: [1],
      }),
    );
    expect(rows[0]).toMatchObject({ total: 1, median: 21 });
    expect(rows[0].shares["21+"]).toBe(100);
  });
});
