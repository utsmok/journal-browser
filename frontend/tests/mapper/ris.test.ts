import { describe, expect, it } from "vitest";

import { toRis } from "@/components/mapper/map/downloads";
import type { Paper } from "@/components/mapper/map/types";

const paper = (over: Partial<Paper> = {}): Paper =>
  ({
    id: "w1",
    work_id: "w1",
    doi: "10.1234/abc",
    title: "Mock loops and blood pumps",
    year: 2021,
    cites: 5,
    venue: "Artificial Organs",
    authors: "A. Jansen, J. de Vries et al.",
    inst: false,
    instPeople: [],
    instGroups: [],
    topic: null,
    abstract: null,
    methods: [],
    targets: [],
    probes: [],
    refs: [],
    x: 0,
    y: 0,
    cluster: 0,
    ...over,
  }) as Paper;

describe("toRis", () => {
  it("serializes a paper through the citation-js RIS plugin", async () => {
    const ris = await toRis([paper()]);
    expect(ris).toContain("TY  - JOUR");
    expect(ris).toContain("TI  - Mock loops and blood pumps");
    expect(ris).toContain("AU  - A. Jansen");
    expect(ris).toContain("AU  - J. de Vries");
    expect(ris).not.toContain("et al");
    expect(ris).toContain("PY  - 2021");
    expect(ris).toContain("T2  - Artificial Organs");
    expect(ris).toContain("DO  - 10.1234/abc");
    expect(ris).toContain("UR  - https://doi.org/10.1234/abc");
    expect(ris).toContain("ER  -");
  });

  it("falls back to the OpenAlex url and leaves missing fields out", async () => {
    const ris = await toRis([
      paper({ id: "w9", work_id: "w9", doi: null, year: null, venue: null, authors: "" }),
    ]);
    expect(ris).toContain("UR  - https://openalex.org/w9");
    expect(ris).not.toContain("PY  -");
    expect(ris).not.toContain("AU  -");
    expect(ris).not.toContain("DO  -");
    expect(ris).not.toContain("T2  -");
  });

  it("returns an empty string for no papers", async () => {
    expect(await toRis([])).toBe("");
  });
});
