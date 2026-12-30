import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { FocusPicker } from "@/components/cited/cocitation-tab";
import cited from "@/messages/en/cited.json";
import common from "@/messages/en/common.json";

const MOCK_ROWS = [
  { source_id: "S1", name: "Nature", issn_l: "0028-0836", citing_works: 42 },
  { source_id: "S2", name: "Science", issn_l: "0036-8075", citing_works: 35 },
  { source_id: "S3", name: "PNAS", issn_l: "0027-8424", citing_works: 20 },
];

vi.mock("@/hooks/use-api", () => ({
  useCitedCocitation: () => ({ data: undefined, isPending: false, isError: false }),
  useCitedCocitationSearch: (_filters: unknown, q: string) => ({
    isPending: false,
    data: q.length >= 2 ? { rows: MOCK_ROWS } : undefined,
  }),
}));

afterEach(cleanup);

function renderPicker(onSelect = vi.fn()) {
  render(
    <NextIntlClientProvider locale="en" messages={{ common, cited }}>
      <div>
        <FocusPicker filters={{}} focus="" onSelect={onSelect} />
        <button type="button">Outside control</button>
      </div>
    </NextIntlClientProvider>,
  );
  return { onSelect };
}

describe("FocusPicker with useCombobox", () => {
  it("exposes combobox and listbox ARIA attributes and supports keyboard navigation", () => {
    const { onSelect } = renderPicker();

    const input = screen.getByRole("combobox", { name: cited.tabs.cocitation.searchLabel });
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(input).toHaveAttribute("aria-autocomplete", "list");
    const listboxId = input.getAttribute("aria-controls");
    expect(listboxId).toBeTruthy();

    fireEvent.change(input, { target: { value: "na" } });
    expect(input).toHaveAttribute("aria-expanded", "true");

    const listbox = screen.getByRole("listbox", { name: cited.tabs.cocitation.suggestionsLabel });
    expect(listbox).toHaveAttribute("id", listboxId);

    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(3);
    for (const option of options) {
      expect(option).toHaveClass(
        "focus-visible:ring-2",
        "focus-visible:ring-inset",
        "focus-visible:ring-[var(--ring)]",
      );
    }

    // ArrowDown moves active descendant to first option
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    expect(options[0]).toHaveClass("ring-2", "ring-[var(--ring)]");

    // End moves to last option
    fireEvent.keyDown(input, { key: "End" });
    expect(input).toHaveAttribute("aria-activedescendant", options[2].id);
    expect(options[2]).toHaveAttribute("aria-selected", "true");

    // ArrowUp moves to second option
    fireEvent.keyDown(input, { key: "ArrowUp" });
    expect(input).toHaveAttribute("aria-activedescendant", options[1].id);
    expect(options[1]).toHaveAttribute("aria-selected", "true");

    // Home moves back to first option
    fireEvent.keyDown(input, { key: "Home" });
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);

    // Enter selects the active option and closes the listbox
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledWith("S1");
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("closes on Escape, outside click, and blur to an outside element", () => {
    renderPicker();
    const input = screen.getByRole("combobox", { name: cited.tabs.cocitation.searchLabel });
    const outside = screen.getByRole("button", { name: "Outside control" });

    // Escape closes
    fireEvent.change(input, { target: { value: "na" } });
    expect(input).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(input, { key: "Escape" });
    expect(input).toHaveAttribute("aria-expanded", "false");

    // Outside mousedown closes
    fireEvent.focus(input);
    expect(input).toHaveAttribute("aria-expanded", "true");
    fireEvent.mouseDown(outside);
    expect(input).toHaveAttribute("aria-expanded", "false");

    // Blur to outside element closes
    fireEvent.focus(input);
    expect(input).toHaveAttribute("aria-expanded", "true");
    fireEvent.blur(input, { relatedTarget: outside });
    expect(input).toHaveAttribute("aria-expanded", "false");
  });
});
