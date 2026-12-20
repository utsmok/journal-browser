import { describe, expect, it } from "vitest";

import { mergeSettings } from "@/components/mapper/workspace/project-settings-dialog";

const off = {
  pubmed: false,
  icite: false,
  rxiv: false,
  dblp: false,
  zenodo: false,
  semanticscholar: false,
};

describe("mergeSettings", () => {
  it("writes the dialog values and keeps unrelated settings", () => {
    const merged = mergeSettings(
      { sapbert: true, exclude_retracted: false },
      {
        institutionCode: "",
        europepmc: true,
        pubmed: true,
        icite: false,
        rxiv: true,
        dblp: false,
        zenodo: false,
        semanticscholar: true,
        coreFulltext: false,
        freshnessDays: "14",
      },
    );
    expect(merged).toEqual({
      sapbert: true,
      exclude_retracted: false,
      europepmc: true,
      pubmed: true,
      icite: false,
      rxiv: true,
      dblp: false,
      zenodo: false,
      semanticscholar: true,
      core_fulltext: false,
      freshness_days: 14,
    });
  });

  it("drops the freshness override when empty so the default applies", () => {
    const merged = mergeSettings(
      { freshness_days: 90 },
      {
        institutionCode: "",
        europepmc: false,
        ...off,
        coreFulltext: false,
        freshnessDays: "",
      },
    );
    expect(merged).toEqual({ europepmc: false, ...off, core_fulltext: false });
  });

  it("ignores a nonsense freshness value", () => {
    const merged = mergeSettings(
      {},
      {
        institutionCode: "",
        europepmc: false,
        ...off,
        coreFulltext: true,
        freshnessDays: "soon",
      },
    );
    expect(merged).toEqual({ europepmc: false, ...off, core_fulltext: true });
  });
});
