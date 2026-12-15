import { describe, expect, it } from "vitest";

import { exportQueries } from "@/lib/mapper/query-export";

describe("exportQueries", () => {
  it("translates the query string into the four target dialects", () => {
    const rows = exportQueries('("mock circulatory loop"|mcl) AND (renal) NOT ("in silico")');
    expect(rows.map((r) => r.label)).toEqual([
      "PubMed",
      "Scopus",
      "Web of Science",
      "Ovid MEDLINE",
    ]);
    for (const row of rows) {
      expect(row.query).toContain("mock circulatory loop");
      expect(row.query).toMatch(/AND/);
      expect(row.query).toMatch(/NOT/);
    }
    // Scopus requires the explicit AND NOT; PubMed and WoS accept NOT.
    expect(rows[0].query).toContain("NOT");
    expect(rows[1].query).toContain("AND NOT");
    expect(rows[2].query).toContain("NOT");
    expect(rows[3].query).toContain("NOT");
  });

  it("returns nothing for an empty query", () => {
    expect(exportQueries("")).toEqual([]);
    expect(exportQueries("   ")).toEqual([]);
  });
});
