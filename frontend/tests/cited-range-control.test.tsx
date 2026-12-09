import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import {
  buildRangeValue,
  citingRangePatch,
  RangeControl,
  seedRange,
} from "@/components/cited/filters";
import cited from "@/messages/en/cited.json";

describe("RangeControl helpers and commit behaviour", () => {
  beforeEach(() => {
    cleanup();
  });

  it("parses single numbers, open bounds, and negative bounds in seedRange", () => {
    expect(seedRange(undefined)).toEqual(["", ""]);
    expect(seedRange("2022")).toEqual(["2022", "2022"]);
    expect(seedRange("2020-")).toEqual(["2020", ""]);
    expect(seedRange("-2024")).toEqual(["", "2024"]);
    expect(seedRange("-5--1")).toEqual(["-5", "-1"]);
    expect(seedRange("-3-5")).toEqual(["-3", "5"]);
  });

  it("rejects partial years and inverted bounds in buildRangeValue", () => {
    expect(buildRangeValue("", "", { year: true })).toBeUndefined();
    expect(buildRangeValue("2", "", { year: true })).toBeNull();
    expect(buildRangeValue("202", "", { year: true })).toBeNull();
    expect(buildRangeValue("2025", "2020", { year: true })).toBeNull();
    expect(buildRangeValue("2020", "2025", { year: true })).toBe("2020-2025");
    expect(buildRangeValue("-5", "-10")).toBeNull();
    expect(buildRangeValue("-5", "2")).toBe("-5-2");
  });

  it("commits only on blur or Enter when valid, avoiding keystroke 400s", () => {
    const onCommit = vi.fn();
    render(
      <NextIntlClientProvider locale="en" messages={{ cited }}>
        <RangeControl label="Cited works published" value={undefined} year onCommit={onCommit} />
      </NextIntlClientProvider>,
    );
    const fromInput = screen.getByLabelText("Cited works published: From");

    fireEvent.change(fromInput, { target: { value: "2" } });
    fireEvent.change(fromInput, { target: { value: "20" } });
    fireEvent.change(fromInput, { target: { value: "202" } });
    fireEvent.blur(fromInput);
    expect(onCommit).not.toHaveBeenCalled();

    fireEvent.change(fromInput, { target: { value: "2020" } });
    expect(onCommit).not.toHaveBeenCalled();

    fireEvent.keyDown(fromInput, { key: "Enter" });
    expect(onCommit).toHaveBeenCalledTimes(1);
    expect(onCommit).toHaveBeenCalledWith("2020-");
  });
});

describe("citingRangePatch", () => {
  it("marks ranges that reach into the incomplete year as partial", () => {
    expect(citingRangePatch("2020-", 2025)).toEqual({ cy: "2020-", partial: true });
    expect(citingRangePatch("2020-2026", 2025)).toEqual({ cy: "2020-2026", partial: true });
  });

  it("drops partial again for ranges inside the complete years", () => {
    expect(citingRangePatch("2020-2025", 2025)).toEqual({ cy: "2020-2025", partial: undefined });
    expect(citingRangePatch("2021", 2025)).toEqual({ cy: "2021", partial: undefined });
  });

  it("clears both values with an undefined range", () => {
    expect(citingRangePatch(undefined, 2025)).toEqual({ cy: undefined, partial: undefined });
  });
});
