import { describe, expect, it } from "vitest";

import {
  buildFindings,
  buildReportMarkdown,
  quoteKey,
  readCuration,
  trendFromYears,
  type CoverageFacts,
} from "@/components/mapper/map/report-findings";
import type {
  Cell,
  ClosestWork,
  MapData,
  Method,
  Paper,
  Probe,
  Quote,
  Target,
} from "@/components/mapper/map/types";

const method = (id: string, label: string): Method =>
  ({ id, label, short: label, abstraction: "in vitro" }) as Method;
const target = (id: string, label: string): Target => ({ id, label, kind: "device" }) as Target;

const cell = (
  m: string,
  t: string,
  total: number,
  expected: number | null,
  verdict: Cell["verdict"],
  years: Record<string, number> = {},
  gap = false,
): Cell => ({
  m,
  t,
  total,
  inst: null,
  modifier: null,
  modifier_inst: null,
  years,
  top: [],
  expected,
  verdict,
  gap,
  key: `${m}|${t}`,
});

const closest = (workId: string, title: string, year: number): ClosestWork => ({
  work_id: workId,
  openalex_id: null,
  doi: `10.500/${workId}`,
  title,
  year,
  score: 0.9,
});

const paper = (id: string, inst = false): Paper =>
  ({
    id,
    work_id: id,
    doi: `10.1/${id}`,
    title: `Paper ${id}`,
    year: 2023,
    cites: 1,
    venue: "Journal",
    authors: "A. Author",
    inst,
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
  }) as Paper;

const map = (over: Partial<MapData> = {}): MapData =>
  ({
    generated: "2026-12-15T10:00:00Z",
    generated_from: {
      project_id: "p1",
      project_name: "Blood devices",
      spec_hash: "abc",
      spec_changed: false,
    },
    meta: {
      brief: "The review brief.",
      institution: null,
      scope: null,
      modifier: null,
      calibration: {
        dispersion_size: null,
        simulated_matrices: 0,
        judged_cells: 0,
        false_deficit_rate: null,
        false_surplus_rate: null,
        rules: { min_expected: 5, deficit_ratio: 0.5, surplus_ratio: 2 },
      },
      noiseSimilarity: 0,
      skippedNoise: 0,
    },
    methods: [method("mcl", "Mock loops"), method("ooc", "Organ on chip")],
    targets: [target("vad", "blood pumps"), target("ecmo", "ECMO")],
    cells: [],
    probes: [],
    clusters: [],
    papers: [],
    quotes: [],
    institution: {
      name: null,
      code: null,
      people: [],
      partners: [],
      funders: [],
      journals: [],
    },
    ...over,
  }) as unknown as MapData;

const risingYears = (start: number, low: number, high: number): Record<string, number> => {
  const years: Record<string, number> = {};
  for (let i = 0; i < 5; i++) years[String(start + i)] = low;
  for (let i = 5; i < 10; i++) years[String(start + i)] = high;
  return years;
};

describe("trendFromYears", () => {
  it("compares the earlier and later half of the recent years", () => {
    expect(trendFromYears(risingYears(2016, 2, 10))).toBe("rising");
    expect(trendFromYears(risingYears(2016, 10, 2))).toBe("falling");
    expect(trendFromYears(risingYears(2016, 5, 5))).toBe("flat");
  });

  it("returns null when the cell spans too few years", () => {
    expect(trendFromYears({ "2023": 5, "2024": 6 })).toBe(null);
    expect(trendFromYears({})).toBe(null);
  });
});

describe("readCuration", () => {
  it("reads the curation state and degrades to no stars", () => {
    const curation = readCuration({
      curation: { works: { w2: { starred: true } }, quotes: { "u::q": { hidden: true } } },
    });
    expect(curation.works["w2"]?.starred).toBe(true);
    expect(curation.quotes["u::q"]?.hidden).toBe(true);
    expect(readCuration(undefined)).toEqual({ works: {}, quotes: {}, matrix: {} });
    expect(readCuration({ curation: "junk" })).toEqual({ works: {}, quotes: {}, matrix: {} });
  });

  it("builds the quote key from url and full text", () => {
    expect(quoteKey({ url: "https://a", quote: "text" })).toBe("https://a::text");
  });
});

describe("buildFindings", () => {
  it("states the map overview, deficits with expected counts and trend, and absolute gaps", () => {
    const data = map({
      papers: [paper("w1"), paper("w2"), paper("w3"), paper("w4")],
      cells: [
        cell("mcl", "vad", 10, 40, "deficit", risingYears(2016, 2, 10)),
        cell("mcl", "ecmo", 3, 4, "as expected"),
        cell("ooc", "vad", 50, 20, "surplus"),
        cell("ooc", "ecmo", 2, null, null, {}, true),
      ],
    });
    const sentences = buildFindings(data).map((f) => f.sentence);
    expect(sentences[0]).toBe("The map holds 4 papers across 2 approaches and 2 targets.");
    expect(sentences).toContain(
      "Deficit in Mock loops work on blood pumps: 10 papers where 40 are expected. The yearly count is rising from 2016 to 2025.",
    );
    expect(sentences).toContain(
      "Surplus in Organ on chip work on blood pumps: 50 papers where 20 are expected.",
    );
    expect(sentences).toContain(
      "1 approach and target pair is an absolute gap with too few papers to compare.",
    );
    const views = buildFindings(data).map((f) => f.view);
    expect(views.every((view) => ["map", "matrix"].includes(view))).toBe(true);
  });

  it("picks the starred closest work, skips hidden ones, and links to the closest view", () => {
    const probe = (closestWorks: ClosestWork[]): Probe =>
      ({
        id: "p1",
        label: "Real-blood device gap",
        query: "q",
        statement: "s",
        total: 5,
        top: [],
        closest: closestWorks,
      }) as Probe;

    const starred = buildFindings(
      map({
        probes: [probe([closest("w1", "Chip ECMO", 2024), closest("w2", "Older work", 2019)])],
      }),
      readCuration({ curation: { works: { w2: { starred: true } } } }),
    ).find((f) => f.view === "closest");
    expect(starred?.sentence).toBe(
      "Closest to Real-blood device gap: Older work (2019), the starred pick.",
    );

    const hiddenFirst = buildFindings(
      map({
        probes: [probe([closest("w1", "Chip ECMO", 2024), closest("w2", "Older work", 2019)])],
      }),
      readCuration({ curation: { works: { w1: { hidden: true } } } }),
    ).find((f) => f.sentence.includes("Closest to"));
    expect(hiddenFirst?.sentence).toContain("Older work");
  });

  it("reports the quote count with a starred example and drops hidden quotes", () => {
    const q1: Quote = {
      quote: "Real-blood validation remains unclear.",
      url: "https://a",
      score: 1,
    };
    const q2: Quote = {
      quote: "Few studies combine blood and tissue.",
      url: "https://b",
      score: 2,
    };
    const data = map({ quotes: [q1, q2] });

    const plain = buildFindings(data).find((f) => f.sentence.includes("review sentences"));
    expect(plain?.sentence).toBe(
      '2 review sentences name the gap; for example: "Real-blood validation remains unclear."',
    );

    const starred = buildFindings(
      data,
      readCuration({ curation: { quotes: { [quoteKey(q2)]: { starred: true } } } }),
    ).find((f) => f.sentence.includes("review sentences"));
    expect(starred?.sentence).toContain("Few studies combine blood and tissue.");

    const hidden = buildFindings(
      map({ quotes: [q1] }),
      readCuration({ curation: { quotes: { [quoteKey(q1)]: { hidden: true } } } }),
    ).filter((f) => f.sentence.includes("review sentences"));
    expect(hidden).toEqual([]);
  });

  it("counts home-institution papers, people and the top partner", () => {
    const data = map({
      papers: [paper("w1", true), paper("w2", true), paper("w3")],
      institution: {
        name: "Test University",
        code: "tu",
        people: [
          { id: "u1", name: "A", groups: [], papers: ["w1"] },
          { id: "u2", name: "B", groups: [], papers: ["w2"] },
          { id: "u3", name: "C", groups: [], papers: [] },
        ],
        partners: [
          { ror: "", name: "Partner BV", country: "", orgType: "", count: 3, papers: [] },
          { ror: "", name: "Other AB", country: "", orgType: "", count: 1, papers: [] },
        ],
        funders: [],
        journals: [],
      },
    });
    const finding = buildFindings(data).find((f) => f.view === "institution");
    expect(finding?.sentence).toBe(
      "2 papers in the map have an author from Test University, written by 2 people; the most common external partner is Partner BV (3 papers).",
    );
  });

  it("drops findings from hidden matrix rows and columns", () => {
    const data = map({
      papers: [paper("w1")],
      cells: [
        cell("mcl", "vad", 10, 40, "deficit"),
        cell("ooc", "vad", 50, 20, "surplus"),
        cell("mcl", "ecmo", 2, null, null, {}, true),
      ],
    });
    const all = buildFindings(data);
    expect(all.some((f) => f.sentence.includes("Deficit in Mock loops"))).toBe(true);

    const hiddenRow = buildFindings(
      data,
      readCuration({ curation: { matrix: { hiddenRows: ["mcl"] } } }),
    );
    expect(hiddenRow.some((f) => f.sentence.includes("Mock loops"))).toBe(false);
    expect(hiddenRow.some((f) => f.sentence.includes("Surplus in Organ on chip"))).toBe(true);
    expect(hiddenRow.some((f) => f.sentence.includes("absolute gap"))).toBe(false);

    const hiddenCol = buildFindings(
      data,
      readCuration({ curation: { matrix: { hiddenCols: ["vad"] } } }),
    );
    expect(hiddenCol.some((f) => f.sentence.includes("blood pumps"))).toBe(false);
  });

  it("appends the query coverage once it was computed", () => {
    const data = map({});
    expect(buildFindings(data).some((f) => f.view === "query")).toBe(false);
    const coverage: CoverageFacts = { total: 1500, coreCovered: 8, coreTotal: 10, missed: 2 };
    const finding = buildFindings(data, undefined, coverage).find((f) => f.view === "query");
    expect(finding?.sentence).toBe(
      "The query matches 1,500 works and covers 8 of 10 core papers; 2 core papers sit outside it.",
    );
  });
});

describe("buildReportMarkdown", () => {
  it("renders the findings, closest works with links, quotes, and institution counts", () => {
    const probe: Probe = {
      id: "p1",
      label: "Real-blood device gap",
      query: "q",
      statement: "s",
      total: 5,
      top: [],
      closest: [closest("w1", "Chip ECMO with whole blood", 2024)],
    };
    const data = map({
      papers: [paper("w1", true)],
      probes: [probe],
      quotes: [{ quote: "Real-blood validation remains unclear.", url: "https://a", score: 1 }],
      institution: {
        name: "Test University",
        code: "tu",
        people: [{ id: "u1", name: "A", groups: [], papers: ["w1"] }],
        partners: [{ ror: "", name: "Partner BV", country: "", orgType: "", count: 3, papers: [] }],
        funders: [{ openalexId: null, name: "NWO", count: 2, papers: [] }],
        journals: [],
      },
    }) as unknown as MapData;

    const md = buildReportMarkdown(data, undefined, null, "Blood devices review");
    expect(md).toContain("# Literature map: Blood devices review");
    expect(md).toContain("## Findings");
    expect(md).toContain("- The map holds 1 paper across 2 approaches and 2 targets.");
    expect(md).toContain(
      "- Real-blood device gap: Chip ECMO with whole blood (2024) ([link](https://doi.org/10.500/w1))",
    );
    expect(md).toContain('- "Real-blood validation remains unclear." ([source](https://a))');
    expect(md).toContain("- Test University: 1 paper by 1 person.");
    expect(md).toContain("- Partners: Partner BV (3 papers).");
    expect(md).toContain("- Funders: NWO (2 papers).");
    expect(md).not.toContain("## Query coverage");
  });

  it("leaves out hidden quotes and marks starred ones", () => {
    const q: Quote = { quote: "A gap sentence.", url: "https://a", score: 1 };
    const data = map({ quotes: [q] });
    const hidden = buildReportMarkdown(
      data,
      readCuration({ curation: { quotes: { [quoteKey(q)]: { hidden: true } } } }),
    );
    expect(hidden).toContain("No gap sentences were extracted");

    const starred = buildReportMarkdown(
      data,
      readCuration({ curation: { quotes: { [quoteKey(q)]: { starred: true } } } }),
    );
    expect(starred).toContain('"A gap sentence." (starred)');
  });
});
