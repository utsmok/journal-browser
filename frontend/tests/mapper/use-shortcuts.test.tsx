import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useShortcuts, type ShortcutHandlers } from "@/lib/mapper/use-shortcuts";

function Harness({ handlers, enabled }: { handlers: ShortcutHandlers; enabled?: boolean }) {
  useShortcuts(handlers, enabled);
  return <input aria-label="note" />;
}

describe("useShortcuts", () => {
  afterEach(cleanup);

  it("maps j/k/c/i/x/u to the handlers", () => {
    const handlers: ShortcutHandlers = {
      onMove: vi.fn(),
      onCore: vi.fn(),
      onInclude: vi.fn(),
      onExclude: vi.fn(),
      onUndo: vi.fn(),
    };
    render(<Harness handlers={handlers} />);
    fireEvent.keyDown(window, { key: "j" });
    fireEvent.keyDown(window, { key: "k" });
    fireEvent.keyDown(window, { key: "c" });
    fireEvent.keyDown(window, { key: "i" });
    fireEvent.keyDown(window, { key: "x" });
    fireEvent.keyDown(window, { key: "u" });
    expect(handlers.onMove).toHaveBeenNthCalledWith(1, 1);
    expect(handlers.onMove).toHaveBeenNthCalledWith(2, -1);
    expect(handlers.onCore).toHaveBeenCalledOnce();
    expect(handlers.onInclude).toHaveBeenCalledOnce();
    expect(handlers.onExclude).toHaveBeenCalledOnce();
    expect(handlers.onUndo).toHaveBeenCalledOnce();
  });

  it("ignores keys typed into inputs, selects and editable regions", () => {
    const onInclude = vi.fn();
    const { getByLabelText, container } = render(<Harness handlers={{ onInclude }} />);
    fireEvent.keyDown(getByLabelText("note"), { key: "i" });
    const select = document.createElement("select");
    container.appendChild(select);
    fireEvent.keyDown(select, { key: "i" });
    const editable = document.createElement("div");
    editable.setAttribute("contenteditable", "true");
    container.appendChild(editable);
    fireEvent.keyDown(editable, { key: "i" });
    const textarea = document.createElement("textarea");
    container.appendChild(textarea);
    fireEvent.keyDown(textarea, { key: "x" });
    expect(onInclude).not.toHaveBeenCalled();
    // Outside any typing target the key still works.
    fireEvent.keyDown(window, { key: "i" });
    expect(onInclude).toHaveBeenCalledOnce();
  });

  it("ignores modified keys and unlisted keys", () => {
    const onInclude = vi.fn();
    const onMove = vi.fn();
    render(<Harness handlers={{ onInclude, onMove }} />);
    fireEvent.keyDown(window, { key: "i", ctrlKey: true });
    fireEvent.keyDown(window, { key: "i", metaKey: true });
    fireEvent.keyDown(window, { key: "i", altKey: true });
    fireEvent.keyDown(window, { key: "a" });
    fireEvent.keyDown(window, { key: "J" });
    expect(onInclude).not.toHaveBeenCalled();
    expect(onMove).not.toHaveBeenCalled();
  });

  it("does nothing when disabled and stops after unmount", () => {
    const onInclude = vi.fn();
    const disabled = render(<Harness handlers={{ onInclude }} enabled={false} />);
    fireEvent.keyDown(window, { key: "i" });
    expect(onInclude).not.toHaveBeenCalled();
    disabled.unmount();
    const enabled = render(<Harness handlers={{ onInclude }} />);
    fireEvent.keyDown(window, { key: "i" });
    expect(onInclude).toHaveBeenCalledOnce();
    enabled.unmount();
    fireEvent.keyDown(window, { key: "i" });
    expect(onInclude).toHaveBeenCalledOnce();
  });

  it("acts on the handlers from the latest render", () => {
    const first = { onInclude: vi.fn() };
    const second = { onInclude: vi.fn() };
    const { rerender } = render(<Harness handlers={first} />);
    rerender(<Harness handlers={second} />);
    fireEvent.keyDown(window, { key: "i" });
    expect(first.onInclude).not.toHaveBeenCalled();
    expect(second.onInclude).toHaveBeenCalledOnce();
  });
});
