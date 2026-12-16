import { describe, expect, it } from "vitest";

import { exportPaper, resultsCsv } from "@/components/mapper/results/exports";
import {
  applyFilters,
  EMPTY_FILTERS,
  sortRows,
  type ResultFilters,
  type ResultRow,
} from "@/lib/mapper/results";

const row = (over: Partial<ResultRow> = {}): ResultRow =>
  ({
    work_id: 1,
    state: "candidate",
    rank: 1,
    score: 90,
    title: "Blue light and circadian rhythm",
    authors: ["A. Jansen", "J. de Vries"],
    year: 2021,
    type: "article",
    venue: "Sleep Research",
    doi: "10.1234/abc",
    openalex_id: "w1",
    cited_by_count: 41,
    is_retracted: false,
    has_abstract: true,
    topic: "Circadian rhythms",
    methods: ["keyword", "semantic"],
    via: [],
    signals: {
      keyword_rank: 4,
      semantic_rank: null,
      cites_seeds: 2,
      cited_by_seeds: 1,
      cocitation: 0.5,
      coupling: 0.25,
      similarity: 0.82,
      cited_in_list: 3,
      excluded_share: 0,
    },
    reasons: [],
    cluster: 0,
    x: null,
    y: null,
    new: false,
    ...over,
  }) as ResultRow;

describe("applyFilters", () => {
  it("keeps only candidates on the default open state", () => {
    const rows = [
      row(),
      row({ work_id: 2, state: "core" }),
      row({ work_id: 3, state: "excluded" }),
    ];
    expect(applyFilters(rows, EMPTY_FILTERS).map((r) => r.work_id)).toEqual([1]);
  });

  it("matches venue and type filters only on present values", () => {
    const rows = [
      row({ work_id: 1, venue: "Sleep Research", type: "article" }),
      row({ work_id: 2, venue: null, type: null }),
    ];
    const filters: ResultFilters = {
      ...EMPTY_FILTERS,
      venues: ["Sleep Research"],
      types: ["article"],
    };
    expect(applyFilters(rows, filters).map((r) => r.work_id)).toEqual([1]);
  });

  it("applies the year range with the endpoints included", () => {
    const rows = [
      row({ work_id: 1, year: 2019 }),
      row({ work_id: 2, year: 2020 }),
      row({ work_id: 3, year: 2024 }),
      row({ work_id: 4, year: 2025 }),
      row({ work_id: 5, year: null }),
    ];
    const filters: ResultFilters = { ...EMPTY_FILTERS, yearFrom: 2020, yearTo: 2024 };
    expect(applyFilters(rows, filters).map((r) => r.work_id)).toEqual([2, 3]);
  });

  it("filters by cluster only when the row has one", () => {
    const rows = [row({ work_id: 1, cluster: 3 }), row({ work_id: 2, cluster: null })];
    const filters: ResultFilters = { ...EMPTY_FILTERS, clusters: [3] };
    expect(applyFilters(rows, filters).map((r) => r.work_id)).toEqual([1]);
  });

  it("matches the text filter across title, authors and venue, case insensitive", () => {
    const rows = [
      row({ work_id: 1, title: "Sleep and Memory" }),
      row({ work_id: 2, authors: ["Eva De Vries"], venue: null }),
      row({ work_id: 3, venue: "Journal of Sleep" }),
      row({ work_id: 4, title: "Unrelated", venue: null }),
    ];
    const filters: ResultFilters = { ...EMPTY_FILTERS, text: " sleep" };
    expect(applyFilters(rows, filters).map((r) => r.work_id)).toEqual([1, 3]);
  });

  it("keeps only new rows when onlyNew is set", () => {
    const rows = [row({ work_id: 1, new: true }), row({ work_id: 2, new: false })];
    const filters: ResultFilters = { ...EMPTY_FILTERS, onlyNew: true };
    expect(applyFilters(rows, filters).map((r) => r.work_id)).toEqual([1]);
  });

  it("matches rows that carry any of the selected methods", () => {
    const rows = [
      row({ work_id: 1, methods: ["keyword"] }),
      row({ work_id: 2, methods: ["references"] }),
      row({ work_id: 3, methods: [] }),
    ];
    const filters: ResultFilters = { ...EMPTY_FILTERS, methods: ["references", "citing"] };
    expect(applyFilters(rows, filters).map((r) => r.work_id)).toEqual([2]);
  });
});

describe("sortRows", () => {
  it("sorts by score descending with the rank as the tiebreak", () => {
    const rows = [
      row({ work_id: 1, score: 50, rank: 3 }),
      row({ work_id: 2, score: 90, rank: 2 }),
      row({ work_id: 3, score: 50, rank: 1 }),
    ];
    expect(sortRows(rows, "score").map((r) => r.work_id)).toEqual([2, 3, 1]);
  });

  it("sorts missing signals last in both directions", () => {
    const rows = [
      row({ work_id: 1, signals: { ...row().signals, similarity: null } }),
      row({ work_id: 2, signals: { ...row().signals, similarity: 0.1 } }),
      row({ work_id: 3, signals: { ...row().signals, similarity: 0.9 } }),
    ];
    expect(sortRows(rows, "similarity", true).map((r) => r.work_id)).toEqual([3, 2, 1]);
    expect(sortRows(rows, "similarity", false).map((r) => r.work_id)).toEqual([2, 3, 1]);
  });

  it("inverts rank signals so rank 1 sorts first", () => {
    const rows = [
      row({ work_id: 1, signals: { ...row().signals, keyword_rank: 8 } }),
      row({ work_id: 2, signals: { ...row().signals, keyword_rank: 2 } }),
      row({ work_id: 3, signals: { ...row().signals, keyword_rank: null } }),
    ];
    expect(sortRows(rows, "keyword_rank", true).map((r) => r.work_id)).toEqual([2, 1, 3]);
  });

  it("treats missing years as the oldest", () => {
    const rows = [
      row({ work_id: 1, year: 2001 }),
      row({ work_id: 2, year: null }),
      row({ work_id: 3, year: 2020 }),
    ];
    expect(sortRows(rows, "year", true).map((r) => r.work_id)).toEqual([3, 1, 2]);
  });

  it("combines the seed links for sorting", () => {
    const rows = [
      row({
        work_id: 1,
        signals: { ...row().signals, cites_seeds: 0, cited_by_seeds: 0 },
      }),
      row({
        work_id: 2,
        signals: { ...row().signals, cites_seeds: 1, cited_by_seeds: 0 },
      }),
    ];
    expect(sortRows(rows, "seed_links", true)[0].work_id).toBe(2);
  });
});

describe("resultsCsv", () => {
  it("writes the header, links, score and reasons, RFC 4180 quoted", () => {
    const rows = [
      row({ title: 'The "quoted" title', reasons: [], score: 87.5 }),
      row({
        work_id: 2,
        rank: 2,
        doi: null,
        openalex_id: null,
        venue: null,
        year: null,
        type: null,
        cluster: null,
        topic: null,
      }),
    ];
    const csv = resultsCsv(rows, (r) => `Rank ${r.rank} in keyword search`);
    const lines = csv.split("\r\n");
    expect(lines[0]).toBe(
      '"Rank","Score","Title","Authors","Year","Venue","Type","Citations","State","Methods","Group","Topic","DOI","OpenAlex","Reasons"',
    );
    expect(lines[1]).toContain('"The ""quoted"" title"');
    expect(lines[1]).toContain('"https://doi.org/10.1234/abc"');
    expect(lines[1]).toContain('"https://openalex.org/w1"');
    expect(lines[1]).toContain('"Rank 1 in keyword search"');
    expect(lines[2]).toContain('"Rank 2 in keyword search"');
    // Null venue, year, type, group and topic render as empty fields.
    expect(lines[2]).toContain('"A. Jansen; J. de Vries","","","","41"');
  });

  it("leaves link cells empty without DOI or OpenAlex id", () => {
    const csv = resultsCsv([row({ doi: null, openalex_id: null })], () => "");
    expect(csv.split("\r\n")[1]).toContain(',"","",""');
  });
});

describe("exportPaper", () => {
  it("maps the fields the RIS writer reads", () => {
    const paper = exportPaper(
      row({ authors: ["A. Jansen", "J. de Vries"], doi: "10.1234/abc", openalex_id: "w1" }),
    );
    expect(paper.id).toBe("w1");
    expect(paper.authors).toBe("A. Jansen, J. de Vries");
    expect(paper.doi).toBe("10.1234/abc");
    expect(paper.title).toBe("Blue light and circadian rhythm");
    expect(paper.year).toBe(2021);
    expect(paper.venue).toBe("Sleep Research");
  });

  it("falls back to the work id when no OpenAlex id exists", () => {
    const paper = exportPaper(row({ openalex_id: null, doi: null }));
    expect(paper.id).toBe("1");
    expect(paper.doi).toBeNull();
  });
});
