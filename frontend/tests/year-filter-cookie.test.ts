import { describe, expect, it } from "vitest";

import {
  YEAR_RANGE_COOKIE,
  parseStoredYearRanges,
  serializeYearRangesCookie,
} from "@/lib/year-range-cookie";

describe("parseStoredYearRanges", () => {
  it("accepts plain objects of integer-bounded ranges", () => {
    expect(parseStoredYearRanges('{"utwente":{"from":2020,"to":2024},"tue":{"to":2026}}')).toEqual({
      utwente: { from: 2020, to: 2024 },
      tue: { to: 2026 },
    });
    expect(parseStoredYearRanges("{}")).toEqual({});
  });

  it("returns empty for missing, malformed or non-object input", () => {
    expect(parseStoredYearRanges(undefined)).toEqual({});
    expect(parseStoredYearRanges("")).toEqual({});
    expect(parseStoredYearRanges("not json")).toEqual({});
    expect(parseStoredYearRanges("[]")).toEqual({});
    expect(parseStoredYearRanges("null")).toEqual({});
    expect(parseStoredYearRanges('{"ut":2020}')).toEqual({});
  });

  it("rejects non-integer bounds, unknown keys and empty keys", () => {
    expect(parseStoredYearRanges('{"ut":{"from":2020.5}}')).toEqual({});
    expect(parseStoredYearRanges('{"ut":{"from":"2020"}}')).toEqual({});
    expect(parseStoredYearRanges('{"ut":{"from":2020,"x":1}}')).toEqual({});
    expect(parseStoredYearRanges('{"":{"from":2020}}')).toEqual({});
  });
});

describe("serializeYearRangesCookie", () => {
  it("writes a one-year cookie and expires it when empty", () => {
    expect(serializeYearRangesCookie({ ut: { from: 2020 } })).toBe(
      `${YEAR_RANGE_COOKIE}=%7B%22ut%22%3A%7B%22from%22%3A2020%7D%7D; Path=/; Max-Age=31536000; SameSite=Lax`,
    );
    expect(serializeYearRangesCookie({})).toBe(
      `${YEAR_RANGE_COOKIE}=; Path=/; Max-Age=0; SameSite=Lax`,
    );
  });

  it("round-trips through the parser", () => {
    const ranges = { ut: { from: 2019, to: 2024 }, tue: { to: 2026 } };
    const raw = decodeURIComponent(
      serializeYearRangesCookie(ranges).split(";")[0].split("=").slice(1).join("="),
    );
    expect(parseStoredYearRanges(raw)).toEqual(ranges);
  });
});
