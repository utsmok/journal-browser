import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import "@testing-library/jest-dom/vitest";

import { SearchShortcutHint } from "@/components/ui/search-shortcut-hint";
import { useSearchShortcut } from "@/hooks/use-search-shortcut";

function ShortcutHarness({ showInput = true }: { showInput?: boolean }) {
  useSearchShortcut("listing-search");
  return (
    <div>
      {showInput && <input id="listing-search" type="search" aria-label="Search" />}
      <button type="button">Other control</button>
    </div>
  );
}

const originalPlatform = Object.getOwnPropertyDescriptor(Navigator.prototype, "platform");
const originalUserAgentData = Object.getOwnPropertyDescriptor(Navigator.prototype, "userAgentData");

function setPlatform(platform: string) {
  Object.defineProperty(window.navigator, "userAgentData", {
    value: undefined,
    configurable: true,
  });
  Object.defineProperty(window.navigator, "platform", {
    value: platform,
    configurable: true,
  });
}

afterEach(() => {
  cleanup();
  if (originalPlatform) {
    Object.defineProperty(window.navigator, "platform", originalPlatform);
  }
  if (originalUserAgentData) {
    Object.defineProperty(window.navigator, "userAgentData", originalUserAgentData);
  } else {
    delete (window.navigator as unknown as Record<string, unknown>).userAgentData;
  }
});

describe("useSearchShortcut", () => {
  it("does not focus the search input or prevent default on bare '/'", () => {
    render(<ShortcutHarness />);
    const input = document.getElementById("listing-search") as HTMLInputElement;
    const event = new KeyboardEvent("keydown", { key: "/", cancelable: true });
    window.dispatchEvent(event);

    expect(document.activeElement).not.toBe(input);
    expect(event.defaultPrevented).toBe(false);
  });

  it("focuses the search input and prevents default on Ctrl+K", () => {
    render(<ShortcutHarness />);
    const input = document.getElementById("listing-search") as HTMLInputElement;
    const event = new KeyboardEvent("keydown", { key: "k", ctrlKey: true, cancelable: true });
    window.dispatchEvent(event);

    expect(document.activeElement).toBe(input);
    expect(event.defaultPrevented).toBe(true);
  });

  it("focuses the search input and prevents default on Cmd+K", () => {
    render(<ShortcutHarness />);
    const input = document.getElementById("listing-search") as HTMLInputElement;
    const event = new KeyboardEvent("keydown", { key: "K", metaKey: true, cancelable: true });
    window.dispatchEvent(event);

    expect(document.activeElement).toBe(input);
    expect(event.defaultPrevented).toBe(true);
  });

  it("ignores Ctrl+K and Cmd+K when Alt or Shift is pressed", () => {
    render(<ShortcutHarness />);
    const input = document.getElementById("listing-search") as HTMLInputElement;

    const altEvent = new KeyboardEvent("keydown", {
      key: "k",
      ctrlKey: true,
      altKey: true,
      cancelable: true,
    });
    window.dispatchEvent(altEvent);
    expect(document.activeElement).not.toBe(input);
    expect(altEvent.defaultPrevented).toBe(false);

    const shiftEvent = new KeyboardEvent("keydown", {
      key: "k",
      metaKey: true,
      shiftKey: true,
      cancelable: true,
    });
    window.dispatchEvent(shiftEvent);
    expect(document.activeElement).not.toBe(input);
    expect(shiftEvent.defaultPrevented).toBe(false);
  });

  it("does not prevent default on Ctrl+K when the target search input is absent", () => {
    render(<ShortcutHarness showInput={false} />);
    const event = new KeyboardEvent("keydown", { key: "k", ctrlKey: true, cancelable: true });
    window.dispatchEvent(event);

    expect(event.defaultPrevented).toBe(false);
  });

  it("blurs the focused search input on Escape", () => {
    render(<ShortcutHarness />);
    const input = document.getElementById("listing-search") as HTMLInputElement;
    input.focus();
    expect(document.activeElement).toBe(input);

    fireEvent.keyDown(input, { key: "Escape" });
    expect(document.activeElement).not.toBe(input);
  });
});

describe("SearchShortcutHint", () => {
  it("renders an aria-hidden Ctrl+K hint on non-Apple platforms", () => {
    setPlatform("Linux x86_64");
    const { container } = render(<SearchShortcutHint />);
    const kbd = container.querySelector("kbd");

    expect(kbd).not.toBeNull();
    expect(kbd).toHaveAttribute("aria-hidden", "true");
    expect(kbd).toHaveTextContent("Ctrl+K");
  });

  it("renders an aria-hidden ⌘K hint on Apple platforms", () => {
    setPlatform("MacIntel");
    const { container } = render(<SearchShortcutHint />);
    const kbd = container.querySelector("kbd");

    expect(kbd).not.toBeNull();
    expect(kbd).toHaveAttribute("aria-hidden", "true");
    expect(kbd).toHaveTextContent("⌘K");
  });
});
