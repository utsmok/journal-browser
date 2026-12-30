import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import * as React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { Combobox } from "@/components/ui/combobox";
import { useSheetDialog } from "@/hooks/use-sheet-dialog";

type Fruit = { id: string; label: string };

const FRUITS: Fruit[] = [
  { id: "apple", label: "Apple" },
  { id: "banana", label: "Banana" },
  { id: "cherry", label: "Cherry" },
];

function Harness({
  items = FRUITS,
  loading = false,
  loadingMessage = "Loading…",
  emptyMessage = "No results",
  selectDisabled = false,
  onSelect = vi.fn(),
  initialOpen = false,
}: {
  items?: Fruit[];
  loading?: boolean;
  loadingMessage?: string;
  emptyMessage?: string;
  selectDisabled?: boolean;
  onSelect?: (item: Fruit) => void;
  initialOpen?: boolean;
}) {
  const [value, setValue] = React.useState("");
  const [open, setOpen] = React.useState(initialOpen);
  return (
    <div>
      <Combobox
        id="fruit-combo"
        value={value}
        onValueChange={setValue}
        open={open}
        onOpenChange={setOpen}
        items={items}
        getItemKey={(item) => item.id}
        loading={loading}
        loadingMessage={loadingMessage}
        emptyMessage={emptyMessage}
        selectDisabled={selectDisabled}
        ariaLabel="Pick a fruit"
        listboxLabel="Fruit options"
        onSelect={(item) => {
          onSelect(item);
          setOpen(false);
        }}
        renderOption={(item) => <span>{item.label}</span>}
      />
      <button type="button">Outside</button>
    </div>
  );
}

afterEach(() => {
  cleanup();
});

describe("Combobox", () => {
  it("exposes ARIA 1.2 combobox attributes and navigates options with ArrowDown, ArrowUp, Home, End", () => {
    render(<Harness />);
    const input = screen.getByRole("combobox", { name: "Pick a fruit" });

    expect(input).toHaveAttribute("aria-autocomplete", "list");
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(input).not.toHaveAttribute("aria-controls");
    expect(input).not.toHaveAttribute("aria-activedescendant");

    // ArrowDown opens the listbox and highlights the first option.
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input).toHaveAttribute("aria-expanded", "true");
    const listbox = screen.getByRole("listbox", { name: "Fruit options" });
    expect(input).toHaveAttribute("aria-controls", listbox.id);

    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(3);
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    expect(options[1]).toHaveAttribute("aria-selected", "false");
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);

    // ArrowDown advances and wraps from last to first.
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(options[1]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[1].id);

    fireEvent.keyDown(input, { key: "End" });
    expect(options[2]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[2].id);

    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);

    // ArrowUp wraps from first to last, and Home jumps back to first.
    fireEvent.keyDown(input, { key: "ArrowUp" });
    expect(options[2]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[2].id);

    fireEvent.keyDown(input, { key: "Home" });
    expect(options[0]).toHaveAttribute("aria-selected", "true");
    expect(input).toHaveAttribute("aria-activedescendant", options[0].id);
  });

  it("selects the active option on Enter and closes on Escape while keeping focus", () => {
    const onSelect = vi.fn();
    render(<Harness onSelect={onSelect} />);
    const input = screen.getByRole("combobox", { name: "Pick a fruit" });
    input.focus();

    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });

    expect(onSelect).toHaveBeenCalledWith(FRUITS[1]);
    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();

    // Reopen and dismiss with Escape.
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(input).toHaveAttribute("aria-expanded", "true");
    fireEvent.keyDown(input, { key: "Escape" });

    expect(input).toHaveAttribute("aria-expanded", "false");
    expect(input).not.toHaveAttribute("aria-activedescendant");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(document.activeElement).toBe(input);
  });

  it("prevents blur on option mousedown, selects on click, and dismisses on outside mousedown", () => {
    const onSelect = vi.fn();
    render(<Harness onSelect={onSelect} initialOpen />);
    const options = screen.getAllByRole("option");

    const mouseDownEvent = new MouseEvent("mousedown", { bubbles: true, cancelable: true });
    options[2].dispatchEvent(mouseDownEvent);
    expect(mouseDownEvent.defaultPrevented).toBe(true);

    fireEvent.click(options[2]);
    expect(onSelect).toHaveBeenCalledWith(FRUITS[2]);

    // Reopen and click outside to close.
    const input = screen.getByRole("combobox", { name: "Pick a fruit" });
    fireEvent.focus(input);
    expect(screen.getByRole("listbox")).toBeInTheDocument();
    fireEvent.mouseDown(screen.getByRole("button", { name: "Outside" }));
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("renders loading and empty states in a sibling role=status outside role=listbox", () => {
    const { rerender } = render(<Harness items={[]} loading initialOpen />);
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Loading…");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();

    rerender(<Harness items={[]} loading={false} initialOpen />);
    expect(screen.getByRole("status")).toHaveTextContent("No results");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();

    rerender(<Harness items={FRUITS} loading={false} initialOpen />);
    const listbox = screen.getByRole("listbox");
    const statusAfter = screen.getByRole("status");
    expect(listbox.contains(statusAfter)).toBe(false);
    expect(statusAfter).toHaveTextContent("");
  });

  it("closes when focus leaves, and marks only the popup-closing Escape as handled", () => {
    render(<Harness />);
    const input = screen.getByRole("combobox", { name: "Pick a fruit" });

    fireEvent.focus(input);
    // fireEvent returns false when the handler called preventDefault.
    expect(fireEvent.keyDown(input, { key: "Escape" })).toBe(false);
    expect(fireEvent.keyDown(input, { key: "Escape" })).toBe(true);

    fireEvent.focus(input);
    fireEvent.blur(input, { relatedTarget: screen.getByRole("button", { name: "Outside" }) });
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("keeps an enclosing sheet open when Escape closes the popup", () => {
    const onClose = vi.fn();
    function Sheet() {
      const { panelRef } = useSheetDialog({ open: true, modal: true, onClose });
      return (
        <div ref={panelRef} tabIndex={-1}>
          <Harness />
        </div>
      );
    }
    render(<Sheet />);
    const input = screen.getByRole("combobox", { name: "Pick a fruit" });

    fireEvent.focus(input);
    fireEvent.keyDown(input, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.keyDown(input, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("ignores Enter and click selection when selectDisabled is true", () => {
    const onSelect = vi.fn();
    render(<Harness onSelect={onSelect} selectDisabled initialOpen />);
    const input = screen.getByRole("combobox", { name: "Pick a fruit" });

    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.click(screen.getAllByRole("option")[0]);

    expect(onSelect).not.toHaveBeenCalled();
  });
});
