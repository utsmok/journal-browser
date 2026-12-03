import { describe, expect, it } from "vitest";

import {
  CITED_DEFAULTS,
  hasActiveCitedFilters,
  readCitedParams,
  writeCitedParams,
} from "@/components/cited/cited-params";

describe("cited URL params", () => {
  it("round-trips every parameter, pipe-joining multi values", () => {
    const original = {
      tab: "journals" as const,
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
      sort: "share",
      dir: "asc" as const,
      series: "top:5",
      measure: "per1000",
      smooth: 3 as const,
      split: "P4310319900",
      other: true,
      threshold: 7,
      pick: ["P4310319900", "P4310311975"],
    };

    const qs = writeCitedParams(original);
    const round = new URLSearchParams(qs);
    expect(round.get("units")).toBe("FWT|ET");
    expect(round.get("pick")).toBe("P4310319900|P4310311975");
    expect(round.get("cy")).toBe("2021-2023");
    expect(round.get("split")).toBe("P4310319900");
    expect(round.get("other")).toBe("1");
    expect(readCitedParams(new URLSearchParams(qs))).toEqual(original);
    expect(hasActiveCitedFilters(original)).toBe(true);
  });

  it("keeps split=none (the unknown publisher) and omits other when off", () => {
    expect(readCitedParams(new URLSearchParams("split=none&other=1")).split).toBe("none");
    expect(readCitedParams(new URLSearchParams("split=P1")).other).toBeUndefined();
    const off = { ...CITED_DEFAULTS, tab: "trend" as const, other: false };
    expect(writeCitedParams(off)).toBe("tab=trend");
    expect(readCitedParams(new URLSearchParams("other=true&split=P2"))).toEqual({
      ...CITED_DEFAULTS,
      split: "P2",
      other: true,
    });
  });

  it("reads smooth 2 as the five-year mean and fetched=0 as all works", () => {
    expect(readCitedParams(new URLSearchParams("smooth=2")).smooth).toBe(2);
    expect(readCitedParams(new URLSearchParams("tab=works&fetched=0")).fetched).toBe(false);
    expect(readCitedParams(new URLSearchParams("tab=works")).fetched).toBeUndefined();
    expect(writeCitedParams({ ...CITED_DEFAULTS, fetched: false })).toBe("fetched=0");
  });

  it("omits defaults: the empty URL reads as the unfiltered publishers view", () => {
    expect(writeCitedParams(CITED_DEFAULTS)).toBe("");
    expect(readCitedParams(new URLSearchParams(""))).toEqual(CITED_DEFAULTS);
    expect(hasActiveCitedFilters(readCitedParams(new URLSearchParams("")))).toBe(false);
    expect(readCitedParams(new URLSearchParams("need=closed"))).toEqual(CITED_DEFAULTS);
    expect(readCitedParams(new URLSearchParams("unit=references&smooth=0&threshold=10"))).toEqual(
      CITED_DEFAULTS,
    );
  });

  it("falls back to defaults on unknown or malformed values", () => {
    const sp = new URLSearchParams(
      [
        "tab=bogus",
        "unit=citations",
        "level=department",
        "cy=recent",
        "py=19xx-20xx",
        "age=0;10",
        "deal=maybe",
        "clean=often",
        "own=keep",
        "need=closed|bronze|open",
        "sort=popularity",
        "dir=sideways",
        "series=top:many",
        "measure=hits",
        "smooth=9",
        "threshold=soon",
        "pick=|P4310319900|",
      ].join("&"),
    );
    expect(readCitedParams(sp)).toEqual({
      ...CITED_DEFAULTS,
      // `need` keeps its valid tokens; `pick` keeps its non-empty ones.
      filters: { need: ["closed", "bronze"] },
      pick: ["P4310319900"],
    });
  });

  it("drops sort values the tab does not accept, keeping dir only with a sort", () => {
    expect(readCitedParams(new URLSearchParams("sort=popularity")).sort).toBeUndefined();
    expect(readCitedParams(new URLSearchParams("sort=popularity&dir=asc")).dir).toBeUndefined();
    const ok = readCitedParams(new URLSearchParams("sort=growth&dir=asc"));
    expect(ok.sort).toBe("growth");
    expect(ok.dir).toBe("asc");
    expect(readCitedParams(new URLSearchParams("tab=works&sort=year")).sort).toBe("year");
    expect(readCitedParams(new URLSearchParams("tab=works&sort=cited_by")).sort).toBe("cited_by");
    expect(readCitedParams(new URLSearchParams("tab=works&sort=growth")).sort).toBeUndefined();
  });

  it("treats only filters as active, not view state", () => {
    const viewOnly = readCitedParams(new URLSearchParams("tab=trend&measure=share&smooth=3"));
    expect(hasActiveCitedFilters(viewOnly)).toBe(false);
  });

  it("handles clearing pick and negative/open range params without throwing", () => {
    const cleared = writeCitedParams({ ...CITED_DEFAULTS, tab: "scenario", pick: [] });
    expect(cleared).toBe("tab=scenario");
    const clearedUndefinedPick = writeCitedParams({
      ...CITED_DEFAULTS,
      tab: "scenario",
      pick: undefined as unknown as string[],
    });
    expect(clearedUndefinedPick).toBe("tab=scenario");
    expect(readCitedParams(new URLSearchParams("age=-5--1")).filters.age).toBe("-5--1");
    expect(readCitedParams(new URLSearchParams("py=-2024")).filters.py).toBe("-2024");
  });
});
