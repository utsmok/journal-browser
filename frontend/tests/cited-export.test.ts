import { afterEach, describe, expect, it, vi } from "vitest";

import { citedReferencesExport, matchCitedDois } from "@/lib/api";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("citedReferencesExport", () => {
  const dois = ["10.1000/a", "10.1000/b"];

  it("asks the xlsx route for the Excel download and the csv route for the CSV", () => {
    expect(citedReferencesExport("ut", "excel", "cy=2023", []).path).toBe(
      "/ut/cited/references.xlsx",
    );
    expect(citedReferencesExport("ut", "csv", "cy=2023", []).path).toBe("/ut/cited/references.csv");
  });

  it("sends the DOI list to the workbook only", () => {
    expect(citedReferencesExport("ut", "excel", "cy=2023", dois)).toEqual({
      path: "/ut/cited/references.xlsx",
      query: "cy=2023",
      body: { dois },
    });
    expect(citedReferencesExport("ut", "excel", "cy=2023", []).body).toBeUndefined();
    expect(citedReferencesExport("ut", "csv", "cy=2023", dois).body).toBeUndefined();
  });
});

describe("matchCitedDois", () => {
  it("forwards the cited reference filters as query parameters", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ rows: [] }),
    });
    vi.stubGlobal("fetch", fetchMock);
    await matchCitedDois("ut", { cy: "2023-2025", stype: ["journal"] }, ["10.1000/a"]);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/api/v1/ut/cited/citing/match?");
    expect(url).toContain("cy=2023-2025");
    expect(url).toContain("stype=journal");
    expect(init.method).toBe("POST");
  });
});
