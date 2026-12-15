import { describe, expect, it } from "vitest";

import { confidenceLine, missingSources } from "@/lib/mapper/holdings";

describe("missingSources", () => {
  it("lists the expected sources a seed lacks", () => {
    expect(missingSources(["openalex", "crossref", "openaire", "datacite"])).toEqual([]);
    expect(missingSources(["openalex", "crossref"])).toEqual(["openaire", "datacite"]);
  });

  it("expects Europe PMC only when the project enables it", () => {
    expect(missingSources(["openalex", "crossref", "openaire", "datacite"], false)).toEqual([]);
    expect(missingSources(["openalex", "crossref", "openaire", "datacite"], true)).toEqual([
      "europepmc",
    ]);
  });

  it("flags seeds missing from OpenAlex", () => {
    expect(missingSources(["crossref", "openaire"])).toEqual(["openalex", "datacite"]);
  });
});

describe("confidenceLine", () => {
  it("counts the agreeing record sources", () => {
    expect(confidenceLine(["openalex", "crossref"])).toBe("found by 2 of 4 sources");
    expect(confidenceLine(["openalex", "crossref", "openaire", "datacite"])).toBe(
      "found by 4 of 4 sources",
    );
  });

  it("names sources outside the four", () => {
    expect(confidenceLine(["openalex", "opencitations"])).toBe(
      "found by 2 sources: openalex, opencitations",
    );
  });

  it("answers null without sources", () => {
    expect(confidenceLine([])).toBeNull();
  });
});
