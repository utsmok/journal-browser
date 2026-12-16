import { describe, expect, it } from "vitest";

import {
  chunk,
  splitCitationEntries,
  splitPasteEntries,
  splitSeedIds,
  type ReferenceDraft,
} from "@/lib/mapper/seeds-parse";

describe("splitSeedIds", () => {
  it("splits on line breaks, commas, semicolons and spaces", () => {
    expect(splitSeedIds("10.1234/a\n10.1234/b, PMID:1; arXiv:2001.0001\tW2")).toEqual([
      "10.1234/a",
      "10.1234/b",
      "PMID:1",
      "arXiv:2001.0001",
      "openalex:W2",
    ]);
  });

  it("prefixes bare OpenAlex ids with their scheme", () => {
    expect(splitSeedIds("W123 w456")).toEqual(["openalex:W123", "openalex:w456"]);
  });

  it("leaves DOIs, URLs and scheme:value forms untouched", () => {
    expect(splitSeedIds("https://doi.org/10.1234/x doi:10.1234/y openalex:W9")).toEqual([
      "https://doi.org/10.1234/x",
      "doi:10.1234/y",
      "openalex:W9",
    ]);
  });

  it("collapses duplicates case-insensitively, keeping the first spelling", () => {
    expect(splitSeedIds("10.1234/A 10.1234/a W1 openalex:w1")).toEqual([
      "10.1234/A",
      "openalex:W1",
    ]);
  });

  it("drops empties", () => {
    expect(splitSeedIds("  \n , ; ")).toEqual([]);
  });
});

describe("splitCitationEntries", () => {
  it("sends DOI and PMID entries to import", () => {
    const split = splitCitationEntries([
      { title: "One", DOI: "10.1234/one" },
      { title: "Two", PMID: "42" },
    ]);
    expect(split.ids).toEqual(["10.1234/one", "pmid:42"]);
    expect(split.refs).toEqual([]);
  });

  it("sends title-only entries to matching with authors and year", () => {
    const split = splitCitationEntries([
      {
        title: " Blood damage in pumps ",
        author: [{ family: "Smith", given: "John" }, { given: "Ada" }, { name: "Chen, Wei" }],
        issued: { "date-parts": [[2020, 3]] },
      },
    ]);
    expect(split.ids).toEqual([]);
    expect(split.refs).toEqual([
      {
        title: "Blood damage in pumps",
        authors: ["Smith, John", "Ada", "Chen, Wei"],
        year: 2020,
        doi: null,
      } satisfies ReferenceDraft,
    ]);
  });

  it("drops entries with neither id nor title", () => {
    expect(splitCitationEntries([{ author: [{ family: "Nobody" }] }, null, "x"]).ids).toEqual([]);
    expect(splitCitationEntries([{ author: [{ family: "Nobody" }] }, null]).refs).toEqual([]);
  });

  it("ignores non-array input", () => {
    expect(splitCitationEntries(undefined)).toEqual({ ids: [], refs: [] });
    expect(splitCitationEntries({ title: "One", DOI: "10.1/x" })).toEqual({
      ids: [],
      refs: [],
    });
  });
});

describe("chunk", () => {
  it("splits into max-size groups", () => {
    expect(chunk([1, 2, 3, 4, 5], 2)).toEqual([[1, 2], [3, 4], [5]]);
    expect(chunk([], 25)).toEqual([]);
    expect(chunk([1, 2], 25)).toEqual([[1, 2]]);
  });
});

describe("splitPasteEntries", () => {
  it("sends id lines to the import path, normalized", () => {
    expect(splitPasteEntries("10.1234/a\nPMID:12345, W2")).toEqual({
      ids: ["10.1234/a", "PMID:12345", "openalex:W2"],
      refs: [],
    });
  });

  it("sends every other line to title matching", () => {
    expect(splitPasteEntries("Smith J. Blood damage in pumps. 2020.\n10.1234/a")).toEqual({
      ids: ["10.1234/a"],
      refs: ["Smith J. Blood damage in pumps. 2020."],
    });
  });

  it("treats a doi.org link as an id and blank lines as nothing", () => {
    expect(splitPasteEntries("\nhttps://doi.org/10.1234/a \n")).toEqual({
      ids: ["https://doi.org/10.1234/a"],
      refs: [],
    });
  });
});
