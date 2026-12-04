import { describe, expect, it } from "vitest";

import {
  mixPeriodLabel,
  oaShareOf,
  profileTarget,
  smallMultipleDomain,
} from "@/components/cited/units-helpers";

describe("profileTarget", () => {
  it("defaults the level to faculty and reads the first unit", () => {
    expect(profileTarget({ units: ["ITC", "EEMCS"] })).toEqual({
      level: "faculty",
      unit: "ITC",
    });
  });

  it("keeps an explicit level and ignores an empty unit list", () => {
    expect(profileTarget({ level: "group", units: [] })).toEqual({
      level: "group",
      unit: undefined,
    });
  });
});

describe("smallMultipleDomain", () => {
  it("scales to the data with padding and ignores nulls", () => {
    const { lo, hi } = smallMultipleDomain([0.2, null, 0.4, 0.6]);
    expect(lo).toBeCloseTo(0.2 - 0.08 * 0.4);
    expect(hi).toBeCloseTo(0.6 + 0.08 * 0.4);
  });

  it("gives a constant non-zero series a span around its value", () => {
    const { lo, hi } = smallMultipleDomain([5, null, 5]);
    expect(lo).toBeCloseTo(4.5);
    expect(hi).toBeCloseTo(5.5);
  });

  it("gives an all-zero or empty series a usable span", () => {
    expect(smallMultipleDomain([0, 0, null])).toEqual({ lo: -0.5, hi: 0.5 });
    expect(smallMultipleDomain([null])).toEqual({ lo: 0, hi: 1 });
  });
});

describe("oaShareOf", () => {
  it("sums the open groups over all references", () => {
    expect(
      oaShareOf({ gold: 2, hybrid: 1, diamond: 0, bronze: 1, green: 1, closed: 3, unknown: 2 }),
    ).toBeCloseTo(5 / 10);
  });

  it("returns 0 for an empty split", () => {
    expect(
      oaShareOf({ gold: 0, hybrid: 0, diamond: 0, bronze: 0, green: 0, closed: 0, unknown: 0 }),
    ).toBe(0);
  });
});

describe("mixPeriodLabel", () => {
  it("formats both periods inclusive", () => {
    expect(mixPeriodLabel({ a_from: 2016, a_to: 2020, b_from: 2021, b_to: 2025 })).toEqual({
      a: "2016–2020",
      b: "2021–2025",
    });
  });
});
