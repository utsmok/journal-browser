import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { SortHead } from "@/components/ui/sort-head";
import common from "@/messages/en/common.json";

function mount(props: {
  direction: "asc" | "desc" | null;
  hint?: string;
  natural?: "asc" | "desc";
}) {
  const onSort = vi.fn();
  const { container } = render(
    <NextIntlClientProvider locale="en" messages={{ common }}>
      <SortHead
        label="Works"
        direction={props.direction}
        natural={props.natural}
        hint={props.hint}
        onClick={onSort}
      />
    </NextIntlClientProvider>,
  );
  return { container, button: screen.getByRole("button", { name: "Works" }), onSort };
}

afterEach(cleanup);

describe("SortHead", () => {
  it("shows the unsorted icon and the sort-by sentence", () => {
    const { container, button, onSort } = mount({ direction: null });
    const icon = container.querySelector("svg.lucide-chevrons-up-down");
    expect(icon).not.toBeNull();
    expect(icon).toHaveClass("opacity-50");

    fireEvent.focus(button);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Sort by Works");
    fireEvent.click(button);
    expect(onSort).toHaveBeenCalledTimes(1);
  });

  it("joins the caller's hint with the sort-state sentence", () => {
    const { button } = mount({
      direction: null,
      hint: "All references in the selection.",
    });
    fireEvent.focus(button);
    expect(screen.getByRole("tooltip").textContent).toBe(
      "All references in the selection. Sort by Works",
    );
  });

  it("shows the up arrow and the ascending sentence", () => {
    const { container, button } = mount({ direction: "asc" });
    const icon = container.querySelector("svg.lucide-arrow-up");
    expect(icon).not.toBeNull();
    expect(icon).toHaveClass("text-[var(--primary-text)]");
    fireEvent.focus(button);
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "Sorted A to Z, low to high. Select to reverse.",
    );
  });

  it("shows the down arrow and the descending sentence", () => {
    const { container, button } = mount({ direction: "desc", natural: "desc" });
    const icon = container.querySelector("svg.lucide-arrow-down");
    expect(icon).not.toBeNull();
    expect(icon).toHaveClass("text-[var(--primary-text)]");
    fireEvent.focus(button);
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "Sorted Z to A, high to low. Select to reverse.",
    );
  });

  it("offers reset when sorted away from the natural direction", () => {
    const { button } = mount({ direction: "asc", natural: "desc" });
    fireEvent.focus(button);
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "Sorted A to Z, low to high. Select to reset.",
    );
  });

  it("offers reset for a descending sort of an ascending column", () => {
    const { button } = mount({ direction: "desc", natural: "asc" });
    fireEvent.focus(button);
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "Sorted Z to A, high to low. Select to reset.",
    );
  });
});
