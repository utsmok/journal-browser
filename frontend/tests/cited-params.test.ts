import { describe, expect, it } from "vitest";

import {
  CITED_DEFAULTS,
  completeRange,
  defaultCitingWindow,
  hasActiveCitedFilters,
  incompleteYearsLabel,
  rangeEnd,
  readCitedParams,
  withEnd,
  writeCitedParams,
} from "@/components/cited/cited-params";
import { AGE_MIX_GROUPS, citedAgeMixColor } from "@/components/cited/shared";

describe("cited URL params", () => {
  it("round-trips every parameter, pipe-joining multi values", () => {
    const original = {
      tab: "explore" as const,
      view: "works" as const,
      unit: "citing" as const,
      filters: {
        cy: "2021-2023",
        level: "group" as const,
        units: ["FWT", "ET"],
        ctype: ["article", "chapter"],
        pub: ["P4310319900"],
        imprint: ["none"],
        src: ["S123"],
        stype: ["journal", "conference"],
        wtype: ["article"],
        py: "2019-2024",
        age: "0-10",
        oa: ["closed", "green"],
        lic: ["cc-by", "none"],
        field: ["Physics"],
        deal: "no" as const,
        lang: ["eng", "nld"],
        clean: false,
        own: "exclude" as const,
        need: ["closed", "bronze"],
      },
      series: "top:5",
      smooth: 3 as const,
      split: "kind",
      other: true,
      threshold: 12,
      fetched: false,
      q: "cancer",
      pick: ["1", "2"],
      focus: "P123",
      oaAxis: "published" as const,
      oaRows: "publisher" as const,
      oaMode: "count" as const,
    };
    const url = writeCitedParams(original);
    const read = readCitedParams(new URLSearchParams(url));
    expect(read).toEqual(original);
  });

  it("omits defaults from the URL", () => {
    expect(writeCitedParams(CITED_DEFAULTS)).toBe("");
  });

  it("treats only filters as active, not view state", () => {
    const viewOnly = readCitedParams(new URLSearchParams("tab=trend&measure=share&smooth=3"));
    expect(viewOnly.tab).toBe("explore");
    expect(viewOnly.view).toBe("trend");
    expect(hasActiveCitedFilters(viewOnly)).toBe(false);
  });

  it("defaults the citing window to the last three complete years on the reading views", () => {
    const today = new Date(2026, 11, 4);
    expect(defaultCitingWindow("overview", 2025, today)).toBe("2023-2025");
    expect(defaultCitingWindow("gaps", 2025, today)).toBe("2023-2025");
    expect(defaultCitingWindow("agreements", 2025, today)).toBe("2023-2025");
    expect(defaultCitingWindow("units", 2025, today)).toBeUndefined();
    expect(defaultCitingWindow("explore", 2025, today)).toBeUndefined();
    expect(defaultCitingWindow("overview", undefined, new Date(2027, 0, 1))).toBe("2024-2026");
  });

  it("runs the default window through the current year when the partial year is included", () => {
    const today = new Date(2026, 11, 4);
    expect(defaultCitingWindow("overview", 2025, today, true)).toBe("2024-2026");
    expect(defaultCitingWindow("units", 2025, today, true)).toBeUndefined();
  });

  it("caps the request range at the last complete year unless partial", () => {
    expect(completeRange("2020-", 2025, false)).toBe("2020-2025");
    expect(completeRange("2020-2030", 2025, false)).toBe("2020-2025");
    expect(completeRange("2020-", 2025, true)).toBe("2020-");
    expect(completeRange("2023-2024", 2025, false)).toBe("2023-2024");
    expect(completeRange("2030", 2025, false)).toBe("2030");
    expect(completeRange(undefined, 2025, true)).toBeUndefined();
  });

  it("reads partial=1/true and writes partial=1 only when set", () => {
    expect(readCitedParams(new URLSearchParams("partial=true")).filters.partial).toBe(true);
    expect(readCitedParams(new URLSearchParams("partial=1")).filters.partial).toBe(true);
    expect(readCitedParams(new URLSearchParams("")).filters.partial).toBeUndefined();
    expect(writeCitedParams({ ...CITED_DEFAULTS, filters: { partial: true } })).toBe("partial=1");
    expect(writeCitedParams(CITED_DEFAULTS)).not.toContain("partial");
  });

  it("reads oaMode=count and drops the share default", () => {
    expect(readCitedParams(new URLSearchParams("oaMode=count")).oaMode).toBe("count");
    expect(readCitedParams(new URLSearchParams("oaMode=share")).oaMode).toBeUndefined();
    expect(readCitedParams(new URLSearchParams("")).oaMode).toBeUndefined();
    expect(writeCitedParams({ ...CITED_DEFAULTS, oaMode: "count" })).toBe("oaMode=count");
    expect(writeCitedParams({ ...CITED_DEFAULTS, oaMode: "share" })).toBe("");
  });

  it("rangeEnd returns the end of open-ended and fixed ranges", () => {
    expect(rangeEnd("2020-")).toBeUndefined();
    expect(rangeEnd("2020-2024")).toBe(2024);
    expect(rangeEnd("2021")).toBe(2021);
    expect(rangeEnd("")).toBeUndefined();
    expect(rangeEnd(undefined)).toBeUndefined();
  });

  it("withEnd rewrites the range end and drops collapsed or inverted ranges", () => {
    expect(withEnd("2020-2024", 2026)).toBe("2020-2026");
    expect(withEnd("2020-", 2026)).toBe("2020-2026");
    expect(withEnd("2020-2026", 2026)).toBe("2020-2026");
    expect(withEnd("2026-2026", 2026)).toBeUndefined();
    expect(withEnd("2026", 2025)).toBeUndefined();
    expect(withEnd("2026-2026", 2025)).toBeUndefined();
    expect(withEnd(undefined, 2026)).toBeUndefined();
  });

  it("preserves sort direction even when sort is the default column", () => {
    const parsed = readCitedParams(new URLSearchParams("tab=explore&view=citing&dir=asc"));
    expect(parsed.sort).toBeUndefined();
    expect(parsed.dir).toBe("asc");
  });

  it("labels the incomplete years the checkbox names", () => {
    expect(incompleteYearsLabel(2026, 2025, 2026)).toBe("2026");
    expect(incompleteYearsLabel(2024, 2025, 2026)).toBe("2026");
    expect(incompleteYearsLabel(2027, 2025, 2026)).toBe("2026 to 2027");
  });

  it("colors the age mix buckets on one hue, light to dark", () => {
    const buckets = ["under0", ...AGE_MIX_GROUPS] as string[];
    const colors = buckets.map((bucket) => citedAgeMixColor(bucket));
    expect(new Set(colors).size).toBe(buckets.length);
  });

  it("handles clearing pick and negative/open range params without throwing", () => {
    const cleared = writeCitedParams({ ...CITED_DEFAULTS, tab: "gaps", pick: [] });
    expect(cleared).toBe("tab=gaps");
    const clearedUndefinedPick = writeCitedParams({
      ...CITED_DEFAULTS,
      tab: "gaps",
      pick: undefined as unknown as string[],
    });
    expect(clearedUndefinedPick).toBe("tab=gaps");
    expect(readCitedParams(new URLSearchParams("py=-5-")).filters.py).toBe("-5-");
  });
});
