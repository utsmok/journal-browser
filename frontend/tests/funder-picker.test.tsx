import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { FunderPicker } from "@/components/funder/funder-picker";
import common from "@/messages/en/common.json";

const useFundersMock = vi.fn();
const setFunderMock = vi.fn();
let currentFunder: { id: number; name: string } | null = null;

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: ReactNode;
    [key: string]: unknown;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

vi.mock("@/hooks/use-institution", () => ({
  useInstitution: () => "ut",
}));

vi.mock("@/hooks/use-api", () => ({
  useFunders: (...args: unknown[]) => useFundersMock(...args),
}));

vi.mock("@/lib/funder-prefs", () => ({
  useFunderPrefs: () => [currentFunder, setFunderMock] as const,
}));

function renderPicker() {
  return render(
    <NextIntlClientProvider locale="en" messages={{ common }}>
      <FunderPicker />
    </NextIntlClientProvider>,
  );
}

const SAMPLE_FUNDERS = [
  { id: 10, name: "Wellcome Trust", country: "GB", policy_structured: true, n_ut_works: 42 },
  { id: 20, name: "NWO", country: "NL", policy_structured: false, n_ut_works: 128 },
];

beforeEach(() => {
  vi.useFakeTimers();
  currentFunder = null;
  setFunderMock.mockReset();
  useFundersMock.mockReset();
  useFundersMock.mockReturnValue({
    data: { items: SAMPLE_FUNDERS },
    isPending: false,
    isFetching: false,
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("FunderPicker", () => {
  it("renders valid combobox/listbox semantics with no nested interactive controls inside options", () => {
    renderPicker();
    const input = screen.getByRole("combobox", { name: common.funder.inputLabel });
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(input).toHaveAttribute("aria-autocomplete", "list");

    fireEvent.change(input, { target: { value: "we" } });
    act(() => {
      vi.advanceTimersByTime(160);
    });

    expect(input).toHaveAttribute("aria-expanded", "true");
    const listbox = screen.getByRole("listbox", { name: common.funder.resultsLabel });
    expect(input).toHaveAttribute("aria-controls", listbox.id);

    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(2);
    for (const option of options) {
      expect(option.parentElement).toBe(listbox);
      expect(option.querySelector("button, a, [tabindex]")).toBeNull();
    }

    // Arrow navigation updates aria-selected and aria-activedescendant.
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);

    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(options[1]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[1].id);

    fireEvent.keyDown(input, { key: "ArrowUp" });
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);

    // Enter selects the active funder.
    fireEvent.keyDown(input, { key: "Enter" });
    expect(setFunderMock).toHaveBeenCalledWith({ id: 10, name: "Wellcome Trust" });
  });

  it("closes on Escape and keeps focus on the input", () => {
    renderPicker();
    const input = screen.getByRole("combobox", { name: common.funder.inputLabel });
    input.focus();

    fireEvent.change(input, { target: { value: "nw" } });
    act(() => {
      vi.advanceTimersByTime(160);
    });
    expect(input).toHaveAttribute("aria-expanded", "true");

    fireEvent.keyDown(input, { key: "Escape" });
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(input);
  });

  it("announces loading and empty states via role=status outside role=listbox", () => {
    useFundersMock.mockReturnValue({
      data: undefined,
      isPending: true,
      isFetching: true,
    });
    const { rerender } = renderPicker();
    const input = screen.getByRole("combobox", { name: common.funder.inputLabel });

    fireEvent.change(input, { target: { value: "zz" } });
    act(() => {
      vi.advanceTimersByTime(160);
    });

    expect(screen.getByRole("status")).toHaveTextContent(common.funder.searching);
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();

    useFundersMock.mockReturnValue({
      data: { items: [] },
      isPending: false,
      isFetching: false,
    });
    rerender(
      <NextIntlClientProvider locale="en" messages={{ common }}>
        <FunderPicker />
      </NextIntlClientProvider>,
    );
    expect(screen.getByRole("status")).toHaveTextContent("No funder matches “zz”");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();

    // A failed search has no data and must not claim there is no match.
    useFundersMock.mockReturnValue({ data: undefined, isPending: false, isFetching: false });
    rerender(
      <NextIntlClientProvider locale="en" messages={{ common }}>
        <FunderPicker />
      </NextIntlClientProvider>,
    );
    expect(screen.getByRole("status")).toHaveTextContent("");
  });

  it("exposes the funder detail link and clear button on the selected funder chip", () => {
    currentFunder = { id: 10, name: "Wellcome Trust" };
    renderPicker();

    const detailLink = screen.getByRole("link", {
      name: "View funder page for Wellcome Trust",
    });
    expect(detailLink).toHaveAttribute("href", "/ut/funders/10");
    expect(detailLink).toHaveTextContent(common.funder.view);
    expect(detailLink.getAttribute("aria-label")).toContain(detailLink.textContent ?? "");

    const clearBtn = screen.getByRole("button", { name: "Clear funder Wellcome Trust" });
    fireEvent.click(clearBtn);
    expect(setFunderMock).toHaveBeenCalledWith(null);
  });

  it("moves focus to the clear button on selection and back to the combobox input on clear", () => {
    const { rerender } = renderPicker();
    const input = screen.getByRole("combobox", { name: common.funder.inputLabel });
    // Initial mount must not steal focus.
    expect(document.activeElement).not.toBe(input);

    input.focus();
    fireEvent.change(input, { target: { value: "we" } });
    act(() => {
      vi.advanceTimersByTime(160);
    });
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(setFunderMock).toHaveBeenCalledWith({ id: 10, name: "Wellcome Trust" });

    currentFunder = { id: 10, name: "Wellcome Trust" };
    rerender(
      <NextIntlClientProvider locale="en" messages={{ common }}>
        <FunderPicker />
      </NextIntlClientProvider>,
    );
    const clearBtn = screen.getByRole("button", { name: "Clear funder Wellcome Trust" });
    expect(document.activeElement).toBe(clearBtn);

    fireEvent.click(clearBtn);
    expect(setFunderMock).toHaveBeenCalledWith(null);

    currentFunder = null;
    rerender(
      <NextIntlClientProvider locale="en" messages={{ common }}>
        <FunderPicker />
      </NextIntlClientProvider>,
    );
    const restoredInput = screen.getByRole("combobox", { name: common.funder.inputLabel });
    expect(document.activeElement).toBe(restoredInput);
  });
});
