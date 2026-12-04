import { describe, expect, it } from "vitest";

import cited from "@/messages/en/cited.json";

import { citedTrendRequest } from "@/lib/api";
import {
  fmtGrowthPp,
  needsDefKey,
  needGroups,
  NO_PUBLISHER_ID,
  publisherRowLabel,
} from "@/components/cited/shared";

/** Resolve a dotted key against cited.json the way next-intl would. */
const t = (key: string): string => {
  const node = key
    .split(".")
    .reduce<unknown>((acc, part) => (acc as Record<string, unknown>)?.[part], cited);
  return String(node);
};

describe("needsDefKey", () => {
  // Every combination the switch and a hand-edited URL can produce.
  const switches: string[][] = [
    [],
    ["closed"],
    ["bronze"],
    ["green"],
    ["closed", "bronze"],
    ["closed", "green"],
    ["bronze", "green"],
    ["closed", "bronze", "green"],
  ];

  it("resolves every switch combination to an existing needDefs key", () => {
    for (const need of switches) {
      const key = needsDefKey(need);
      expect(cited.shared.needDefs[key as keyof typeof cited.shared.needDefs]).toBeDefined();
    }
  });

  it("builds keys in fixed closed, bronze, green order regardless of stack order", () => {
    expect(needsDefKey(["bronze", "closed"])).toBe("closed-bronze");
    expect(needsDefKey(["green", "bronze", "closed"])).toBe("closed-bronze-green");
    expect(needsDefKey(undefined)).toBe("closed");
  });

  it("keeps the stack order for counting while the key order is fixed", () => {
    expect(needGroups(["bronze", "closed"])).toEqual(["bronze", "closed"]);
  });
});

describe("fmtGrowthPp", () => {
  it("reads an API growth fraction as percentage points", () => {
    expect(fmtGrowthPp(0.017)).toBe("+1.7 pp");
    expect(fmtGrowthPp(-0.0094)).toBe("-0.9 pp");
    expect(fmtGrowthPp(-0.00004)).toBe("0.0 pp");
    expect(fmtGrowthPp(0)).toBe("0.0 pp");
    expect(fmtGrowthPp(-0)).toBe("0.0 pp");
    expect(fmtGrowthPp(0.0999)).toBe("+10.0 pp");
  });

  it("shows an em dash for null, undefined and NaN", () => {
    expect(fmtGrowthPp(null)).toBe("—");
    expect(fmtGrowthPp(undefined)).toBe("—");
    expect(fmtGrowthPp(Number.NaN)).toBe("—");
  });
});

describe("publisherRowLabel", () => {
  it("labels the repository bundle as No publisher", () => {
    expect(publisherRowLabel(NO_PUBLISHER_ID, null, t)).toBe("No publisher");
    expect(publisherRowLabel(NO_PUBLISHER_ID, "Ignored Name", t)).toBe("No publisher");
  });

  it("prefers the display name, then the raw id", () => {
    expect(publisherRowLabel("P123", "Springer Nature", t)).toBe("Springer Nature");
    expect(publisherRowLabel("I1299303238", null, t)).toBe("I1299303238");
    expect(publisherRowLabel("I1299303238", "", t)).toBe("I1299303238");
  });

  it("keeps Unknown publisher for the null-id row and the none sentinel only", () => {
    expect(publisherRowLabel(null, null, t)).toBe("Unknown publisher");
    expect(publisherRowLabel("none", null, t)).toBe("Unknown publisher");
    expect(publisherRowLabel(undefined, undefined, t)).toBe("Unknown publisher");
  });
});

describe("citedTrendRequest", () => {
  it("passes split=none through so a shared link keeps its chart", () => {
    expect(
      citedTrendRequest("ut", {}, "references", "top:10", "references", 0, "none").query?.split,
    ).toBe("none");
    expect(citedTrendRequest("ut", {}, "references").query?.split).toBeUndefined();
  });

  it("accepts every smoothing value 0 to 3", () => {
    for (const smooth of [0, 1, 2, 3] as const) {
      const query = citedTrendRequest("ut", {}, "references", "top:10", "references", smooth).query;
      expect(query?.smooth).toBe(smooth === 0 ? undefined : smooth);
    }
  });
});
