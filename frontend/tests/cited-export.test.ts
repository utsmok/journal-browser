import { describe, expect, it } from "vitest";

import { citedReferencesExport } from "@/lib/api";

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
