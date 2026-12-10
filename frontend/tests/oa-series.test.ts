import { describe, expect, it } from "vitest";

import { oaStackSeries } from "@/components/cited/oa-series";
import {
  CITED_OA_GROUPS,
  citedOaColor,
  pct,
  READ_SPLIT_COLORS,
  type CitedOaGroup,
  type ReadSplitKey,
} from "@/components/cited/shared";
import type { CitedOaTrendPoint } from "@/lib/api";

const labels = Object.fromEntries(CITED_OA_GROUPS.map((g) => [g, `label:${g}`])) as Record<
  CitedOaGroup,
  string
>;
const readLabels: Record<ReadSplitKey, string> = {
  covered: "covered",
  uncovered: "uncovered",
  open: "open",
};

/** Consistent with the API: `needs_read + needs_uncovered` equals the
 * need-switch groups (here closed + bronze + green). */
function point(overrides: Partial<CitedOaTrendPoint> = {}): CitedOaTrendPoint {
  return {
    year: 2024,
    references: 10,
    known: 10,
    oa: { gold: 2, hybrid: 2, diamond: 2, bronze: 1, green: 2, closed: 1, unknown: 0 },
    needs_read: 3,
    needs_uncovered: 1,
    ...overrides,
  };
}

const NEED_ALL = ["closed", "bronze", "green"];

describe("oaStackSeries", () => {
  it("stacks the open groups plus the two read parts as shares of known", () => {
    const lines = oaStackSeries([point()], { labels, readLabels, need: NEED_ALL });
    expect(lines.map((l) => l.id)).toEqual([
      "gold",
      "hybrid",
      "diamond",
      "needs_read",
      "needs_uncovered",
    ]);
    expect(lines[0].points).toEqual([{ x: 2024, y: 0.2 }]);
    expect(lines.find((l) => l.id === "needs_read")?.points).toEqual([{ x: 2024, y: 0.3 }]);
    // The shares sum to 1.
    const total = lines.reduce((n, l) => n + (l.points[0]?.y ?? 0), 0);
    expect(total).toBeCloseTo(1);
  });

  it("leaves shares null for a year without known references", () => {
    const lines = oaStackSeries([point({ known: 0, needs_read: 0, needs_uncovered: 0 })], {
      labels,
      readLabels,
      need: NEED_ALL,
    });
    expect(lines).toEqual([]);
  });

  it("moves the need-switch groups into the two read parts", () => {
    // bronze alone: covered + uncovered = 1.
    const lines = oaStackSeries([point({ needs_read: 1, needs_uncovered: 0 })], {
      labels,
      readLabels,
      need: ["bronze"],
    });
    const ids = lines.map((l) => l.id);
    expect(ids).not.toContain("bronze");
    expect(ids).toContain("closed");
    expect(lines.find((l) => l.id === "needs_read")?.points).toEqual([{ x: 2024, y: 0.1 }]);
    // A layer without a positive point stays out.
    expect(lines.find((l) => l.id === "needs_uncovered")).toBeUndefined();
  });

  it("drops layers without a single positive point", () => {
    const lines = oaStackSeries(
      [
        point({
          oa: { gold: 0, hybrid: 0, diamond: 2, bronze: 1, green: 2, closed: 1, unknown: 0 },
        }),
      ],
      { labels, readLabels, need: NEED_ALL },
    );
    expect(lines.map((l) => l.id)).toEqual(["diamond", "needs_read", "needs_uncovered"]);
  });

  it("guards NaN shares in pct()", () => {
    expect(pct(Number.NaN)).toBe("—");
    expect(pct(null)).toBe("—");
  });

  it("plots raw counts in count mode and adds the unknown layer", () => {
    const lines = oaStackSeries(
      [
        point({
          known: 8,
          oa: { gold: 2, hybrid: 2, diamond: 2, bronze: 1, green: 1, closed: 0, unknown: 2 },
          needs_read: 1,
          needs_uncovered: 1,
        }),
      ],
      { labels, readLabels, need: ["bronze", "green"], mode: "count", unknownLabel: "Unknown" },
    );
    const ids = lines.map((l) => l.id);
    expect(ids).toContain("unknown");
    expect(lines.find((l) => l.id === "gold")?.points).toEqual([{ x: 2024, y: 2 }]);
    expect(lines.find((l) => l.id === "unknown")?.label).toBe("Unknown");
    // The stack equals all references of the year.
    const total = lines.reduce((n, l) => n + (l.points[0]?.y ?? 0), 0);
    expect(total).toBe(10);
  });

  it("uses the shared colour sources", () => {
    const lines = oaStackSeries([point()], { labels, readLabels, need: NEED_ALL });
    expect(lines.find((l) => l.id === "gold")?.color).toBe(citedOaColor("gold"));
    expect(lines.find((l) => l.id === "needs_read")?.color).toBe(READ_SPLIT_COLORS.covered);
    expect(lines.find((l) => l.id === "needs_uncovered")?.color).toBe(READ_SPLIT_COLORS.uncovered);
  });
});
