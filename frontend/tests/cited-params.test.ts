import { describe, expect, it } from "vitest";

import {
  CITED_DEFAULTS,
  defaultCitingWindow,
  hasActiveCitedFilters,
  readCitedParams,
  writeCitedParams,
} from "@/components/cited/cited-params";

describe("cited URL params", () => {
  it("round-trips every parameter, pipe-joining multi values", () => {
    const original = {
      tab: "explore" as const,
      view: "journals" as const,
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
    expect(round.get("tab")).toBe("explore");
    expect(round.get("view")).toBe("journals");
    expect(readCitedParams(new URLSearchParams(qs))).toEqual(original);
    expect(hasActiveCitedFilters(original)).toBe(true);
  });

  it("keeps split=none (the unknown publisher) and omits other when off", () => {
    expect(readCitedParams(new URLSearchParams("split=none&other=1")).split).toBe("none");
    expect(readCitedParams(new URLSearchParams("split=P1")).other).toBeUndefined();
    const off = {
      ...CITED_DEFAULTS,
      tab: "explore" as const,
      view: "trend" as const,
      other: false,
    };
    expect(writeCitedParams(off)).toBe("tab=explore&view=trend");
    expect(readCitedParams(new URLSearchParams("other=true&split=P2"))).toEqual({
      ...CITED_DEFAULTS,
      split: "P2",
      other: true,
    });
  });

  it("reads smooth 2 as the five-year mean and fetched=0 as all works", () => {
    expect(readCitedParams(new URLSearchParams("smooth=2")).smooth).toBe(2);
    expect(readCitedParams(new URLSearchParams("tab=explore&view=works&fetched=0")).fetched).toBe(
      false,
    );
    expect(readCitedParams(new URLSearchParams("tab=explore&view=works")).fetched).toBeUndefined();
    expect(writeCitedParams({ ...CITED_DEFAULTS, fetched: false })).toBe("fetched=0");
  });

  it("omits defaults: the empty URL reads as the overview tab", () => {
    expect(writeCitedParams(CITED_DEFAULTS)).toBe("");
    expect(readCitedParams(new URLSearchParams(""))).toEqual(CITED_DEFAULTS);
    expect(readCitedParams(new URLSearchParams("tab=explore")).view).toBeUndefined();
    expect(
      readCitedParams(new URLSearchParams("tab=explore&view=publishers")).view,
    ).toBeUndefined();
    expect(hasActiveCitedFilters(readCitedParams(new URLSearchParams("")))).toBe(false);
    expect(readCitedParams(new URLSearchParams("need=closed"))).toEqual(CITED_DEFAULTS);
    expect(readCitedParams(new URLSearchParams("unit=references&smooth=0&threshold=10"))).toEqual(
      CITED_DEFAULTS,
    );
  });

  it("maps the legacy analyst tabs to explore sub-tabs and scenario to gaps", () => {
    for (const view of [
      "publishers",
      "journals",
      "works",
      "citing",
      "cocitation",
      "trend",
      "age",
    ] as const) {
      const legacy = readCitedParams(new URLSearchParams(`tab=${view}`));
      expect(legacy.tab).toBe("explore");
      expect(legacy.view).toBe(view === "publishers" ? undefined : view);
    }
    expect(readCitedParams(new URLSearchParams("tab=scenario"))).toEqual({
      ...CITED_DEFAULTS,
      tab: "gaps",
    });
    // A view param without tab=explore reads as nothing.
    expect(readCitedParams(new URLSearchParams("view=trend")).view).toBeUndefined();
  });

  it("falls back to defaults on unknown or malformed values", () => {
    const sp = new URLSearchParams(
      [
        "tab=bogus",
        "view=bogus",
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

  it("drops sort values the view does not accept, keeping dir only with a sort", () => {
    expect(readCitedParams(new URLSearchParams("sort=popularity")).sort).toBeUndefined();
    expect(readCitedParams(new URLSearchParams("sort=popularity&dir=asc")).dir).toBeUndefined();
    // Sort keys only exist on explore views; overview accepts none.
    expect(
      readCitedParams(new URLSearchParams("tab=explore&sort=popularity&dir=asc")).sort,
    ).toBeUndefined();
    const ok = readCitedParams(new URLSearchParams("tab=explore&sort=growth&dir=asc"));
    expect(ok.sort).toBe("growth");
    expect(ok.dir).toBe("asc");
    expect(readCitedParams(new URLSearchParams("tab=explore&view=works&sort=year")).sort).toBe(
      "year",
    );
    expect(readCitedParams(new URLSearchParams("tab=explore&view=works&sort=cited_by")).sort).toBe(
      "cited_by",
    );
    expect(
      readCitedParams(new URLSearchParams("tab=explore&view=works&sort=growth")).sort,
    ).toBeUndefined();
  });

  it("treats only filters as active, not view state", () => {
    const viewOnly = readCitedParams(new URLSearchParams("tab=trend&measure=share&smooth=3"));
    expect(viewOnly.tab).toBe("explore");
    expect(viewOnly.view).toBe("trend");
    expect(hasActiveCitedFilters(viewOnly)).toBe(false);
  });

  it("defaults the citing window to the last three complete years on the reading views", () => {
    const today = new Date(2026, 11, 4);
    expect(defaultCitingWindow("overview", today)).toBe("2023-2025");
    expect(defaultCitingWindow("gaps", today)).toBe("2023-2025");
    expect(defaultCitingWindow("agreements", today)).toBe("2023-2025");
    expect(defaultCitingWindow("units", today)).toBeUndefined();
    expect(defaultCitingWindow("explore", today)).toBeUndefined();
    expect(defaultCitingWindow("overview", new Date(2027, 0, 1))).toBe("2024-2026");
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
    expect(readCitedParams(new URLSearchParams("age=-5--1")).filters.age).toBe("-5--1");
    expect(readCitedParams(new URLSearchParams("py=-2024")).filters.py).toBe("-2024");
  });
});
