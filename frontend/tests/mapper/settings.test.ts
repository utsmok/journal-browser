import { describe, expect, it } from "vitest";

import { mergeSettings } from "@/components/mapper/workspace/project-settings-dialog";

describe("mergeSettings", () => {
  it("writes the dialog values and keeps unrelated settings", () => {
    const merged = mergeSettings(
      { sapbert: true, exclude_retracted: false },
      { institutionCode: "", europepmc: true, coreFulltext: false, freshnessDays: "14" },
    );
    expect(merged).toEqual({
      sapbert: true,
      exclude_retracted: false,
      europepmc: true,
      core_fulltext: false,
      freshness_days: 14,
    });
  });

  it("drops the freshness override when empty so the default applies", () => {
    const merged = mergeSettings(
      { freshness_days: 90 },
      { institutionCode: "", europepmc: false, coreFulltext: false, freshnessDays: "" },
    );
    expect(merged).toEqual({ europepmc: false, core_fulltext: false });
  });

  it("ignores a nonsense freshness value", () => {
    const merged = mergeSettings(
      {},
      { institutionCode: "", europepmc: false, coreFulltext: true, freshnessDays: "soon" },
    );
    expect(merged).toEqual({ europepmc: false, core_fulltext: true });
  });
});
