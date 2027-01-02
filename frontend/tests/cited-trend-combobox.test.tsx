import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import type { CitedParams } from "@/components/cited/cited-params";
import { TrendTab } from "@/components/cited/trend-tab";
import charts from "@/messages/en/charts.json";
import cited from "@/messages/en/cited.json";
import common from "@/messages/en/common.json";
import journals from "@/messages/en/journals.json";

const useCitedScenarioMock = vi.fn();
const useCitedTrendMock = vi.fn();

vi.mock("@/hooks/use-institution", () => ({
  useInstitution: () => "ut",
}));

vi.mock("@/hooks/use-site-meta", () => ({
  useSiteMeta: () => ({
    name: "University of Twente",
    short: "UT",
    libraryUrl: "https://example.org",
    oaGuideUrl: "https://example.org",
    supportEmail: "oa@example.org",
    adminContact: null,
    researchPortalUrl: "https://example.org",
  }),
}));

vi.mock("@/hooks/use-api", () => ({
  useCitedScenario: (...args: unknown[]) => useCitedScenarioMock(...args),
  useCitedTrend: (...args: unknown[]) => useCitedTrendMock(...args),
}));

const BASE_PARAMS: CitedParams = {
  tab: "explore",
  view: "trend",
  unit: "references",
  pick: [],
  filters: {
    need: ["closed"],
  },
};

const PUBLISHERS = [
  { publisher_id: "pub-elsevier", publisher_name: "Elsevier", references: 1200 },
  { publisher_id: "pub-springer", publisher_name: "Springer Nature", references: 950 },
  { publisher_id: "pub-wiley", publisher_name: "Wiley", references: 410 },
];

beforeEach(() => {
  useCitedScenarioMock.mockReset();
  useCitedTrendMock.mockReset();
  useCitedScenarioMock.mockReturnValue({
    data: { rows: PUBLISHERS },
    isPending: false,
  });
  useCitedTrendMock.mockReturnValue({
    data: {
      years: [2023, 2024],
      series: [{ id: "pub-elsevier", name: "Elsevier", values: [500, 700] }],
      oa_share: null,
      other: null,
      split: null,
    },
    isPending: false,
    isFetching: false,
    isError: false,
  });
});

afterEach(() => {
  cleanup();
});

function renderTrendTab(update = vi.fn()) {
  return {
    update,
    ...render(
      <NextIntlClientProvider locale="en" messages={{ charts, cited, common, journals }}>
        <TrendTab params={BASE_PARAMS} update={update} />
      </NextIntlClientProvider>,
    ),
  };
}

describe("TrendTab publisher filter Combobox", () => {
  it("exposes ARIA 1.2 combobox/listbox semantics and supports Arrow, Home, End, Enter, and Escape", () => {
    const { update } = renderTrendTab();
    const input = screen.getByRole("combobox", { name: cited.tabs.trend.searchPlaceholder });
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(input).toHaveAttribute("aria-autocomplete", "list");

    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: "e" } });

    expect(input).toHaveAttribute("aria-expanded", "true");
    const listbox = screen.getByRole("listbox", { name: cited.tabs.trend.searchResultsLabel });
    expect(input).toHaveAttribute("aria-controls", listbox.id);

    const options = within(listbox).getAllByRole("option");
    expect(options).toHaveLength(3);
    for (const option of options) {
      expect(option.parentElement).toBe(listbox);
      expect(option.querySelector("button, a, [tabindex]")).toBeNull();
    }

    // ArrowDown -> first option, End -> last option, Home -> first option, ArrowDown -> second option.
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);
    fireEvent.keyDown(input, { key: "End" });
    expect(input).toHaveAttribute("aria-activedescendant", options[2].id);
    fireEvent.keyDown(input, { key: "Home" });
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input).toHaveAttribute("aria-activedescendant", options[1].id);

    // Escape closes the listbox and keeps focus on the input.
    input.focus();
    fireEvent.keyDown(input, { key: "Escape" });
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(input);

    // Reopen with ArrowDown and select first option with Enter.
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(input, { key: "Enter" });
    expect(update).toHaveBeenCalledWith({
      pick: ["pub-elsevier"],
      series: "pub-elsevier",
    });
    expect(input).toHaveValue("");
  });

  it("announces empty matches via polite role=status outside role=listbox", () => {
    renderTrendTab();
    const input = screen.getByRole("combobox", { name: cited.tabs.trend.searchPlaceholder });
    fireEvent.focus(input);
    fireEvent.change(input, { target: { value: "zzzzz" } });

    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(cited.tabs.trend.searchNoMatches);
  });
});
