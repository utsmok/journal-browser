import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactElement } from "react";
import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { Hint, InfoTip, placeHint } from "@/components/ui/hint";
import common from "@/messages/en/common.json";

function renderInProvider(ui: ReactElement) {
  return render(
    <NextIntlClientProvider locale="en" messages={{ common }}>
      {ui}
    </NextIntlClientProvider>,
  );
}

function textTrigger(container: HTMLElement) {
  const trigger = container.querySelector("span[tabindex='0']");
  expect(trigger).not.toBeNull();
  return trigger as HTMLElement;
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("Hint", () => {
  it("opens on hover after the delay and closes on leave", () => {
    vi.useFakeTimers();
    const { container } = renderInProvider(
      <Hint content="References counted in the citing window">Works</Hint>,
    );
    const trigger = textTrigger(container);
    expect(trigger).toHaveClass("underline", "decoration-dotted");

    fireEvent.pointerOver(trigger);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(200);
    });
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "References counted in the citing window",
    );
    expect(trigger).toHaveAttribute("aria-describedby");

    fireEvent.pointerOut(trigger);
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(200);
    });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(trigger).not.toHaveAttribute("aria-describedby");
  });

  it("opens at once on keyboard focus and closes on blur", () => {
    const { container } = renderInProvider(<Hint content="Why this column exists">APC</Hint>);
    const trigger = textTrigger(container);
    fireEvent.focus(trigger);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Why this column exists");
    fireEvent.blur(trigger);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("closes on Escape", () => {
    const { container } = renderInProvider(<Hint content="Escape closes me">Works</Hint>);
    const trigger = textTrigger(container);
    fireEvent.focus(trigger);
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  });

  it("keeps only one hint open at a time", () => {
    vi.useFakeTimers();
    const { container } = renderInProvider(
      <>
        <Hint content="First hint">One</Hint>
        <Hint content="Second hint">Two</Hint>
      </>,
    );
    const triggers = container.querySelectorAll("span[tabindex='0']");
    fireEvent.pointerOver(triggers[0]);
    act(() => {
      vi.advanceTimersByTime(200);
    });
    expect(screen.getByRole("tooltip")).toHaveTextContent("First hint");
    fireEvent.pointerOver(triggers[1]);
    act(() => {
      vi.advanceTimersByTime(200);
    });
    expect(screen.getByRole("tooltip")).toHaveTextContent("Second hint");
    expect(screen.queryByText("First hint")).not.toBeInTheDocument();
  });

  it("keeps the hint open while the pointer moves onto it", () => {
    vi.useFakeTimers();
    const { container } = renderInProvider(<Hint content="Reachable hint">Works</Hint>);
    const trigger = textTrigger(container);
    fireEvent.pointerOver(trigger);
    act(() => {
      vi.advanceTimersByTime(200);
    });
    fireEvent.pointerOut(trigger);
    fireEvent.pointerOver(screen.getByRole("tooltip"));
    act(() => {
      vi.advanceTimersByTime(400);
    });
    expect(screen.getByRole("tooltip")).toBeInTheDocument();
  });
});

describe("InfoTip", () => {
  it("opens on click, toggles closed cleanly, keeps aria-expanded in step, and renders inline", () => {
    vi.useFakeTimers();
    const { container } = renderInProvider(
      <InfoTip
        label="Open access"
        content={
          <span>
            Gold, hybrid, diamond, bronze and green count as open. <a href="#more">Read more</a>
          </span>
        }
      />,
    );
    const button = screen.getByRole("button", { name: "More about Open access" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "true");
    const region = screen.getByRole("region", { name: "Open access" });
    expect(region).toHaveTextContent("Gold, hybrid, diamond");
    expect(button.getAttribute("aria-controls")).toBe(region.id);
    expect(container.contains(region)).toBe(true);
    expect(screen.getByRole("link", { name: "Read more" })).toBeInTheDocument();

    // Pointer leaving the button does not close a click-pinned disclosure.
    fireEvent.pointerOut(button);
    act(() => {
      vi.advanceTimersByTime(300);
    });
    expect(screen.getByRole("region", { name: "Open access" })).toBeInTheDocument();

    // Re-clicking closes it.
    fireEvent.click(button);
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("region")).not.toBeInTheDocument();

    // Escape also closes it.
    fireEvent.click(button);
    expect(screen.getByRole("region")).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
  });

  it("closes on a pointer press outside", () => {
    renderInProvider(<InfoTip label="Agreements" content="Read and publish deals" />);
    const button = screen.getByRole("button", { name: "More about Agreements" });
    fireEvent.click(button);
    expect(screen.getByRole("region", { name: "Agreements" })).toBeInTheDocument();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("region")).not.toBeInTheDocument();
  });
});

describe("placeHint", () => {
  const viewport = { width: 1000, height: 800 };

  it("places below the anchor by default", () => {
    const anchor = { top: 100, left: 400, width: 80, height: 24 };
    const placed = placeHint(anchor, { width: 200, height: 60 }, viewport);
    expect(placed.side).toBe("bottom");
    expect(placed.top).toBeGreaterThanOrEqual(anchor.top + anchor.height);
    expect(placed.top + 60).toBeLessThanOrEqual(viewport.height - 8);
    expect(placed.left + 100).toBeCloseTo(anchor.left + anchor.width / 2);
  });

  it("moves above when the space below is too small", () => {
    const anchor = { top: 760, left: 400, width: 80, height: 24 };
    const placed = placeHint(anchor, { width: 200, height: 60 }, viewport);
    expect(placed.side).toBe("top");
    expect(placed.top + 60).toBeLessThanOrEqual(anchor.top);
  });

  it("flips to the requested other side when that side has no room", () => {
    const nearTop = { top: 2, left: 400, width: 80, height: 24 };
    expect(placeHint(nearTop, { width: 200, height: 60 }, viewport, "top").side).toBe("bottom");
    const nearBottom = { top: 760, left: 400, width: 80, height: 24 };
    expect(placeHint(nearBottom, { width: 200, height: 60 }, viewport, "bottom").side).toBe("top");
  });

  it("clamps into the viewport with an 8 px margin", () => {
    // A hint taller than the space on either side flips to the other side
    // and is clamped vertically.
    const tall = placeHint(
      { top: 100, left: 400, width: 80, height: 24 },
      { width: 200, height: 700 },
      viewport,
      "top",
    );
    expect(tall.side).toBe("bottom");
    expect(tall.top).toBeGreaterThanOrEqual(8);
    expect(tall.top + 700).toBeLessThanOrEqual(viewport.height - 8);
    // A hint centred past the right edge is clamped horizontally.
    const right = placeHint(
      { top: 100, left: 940, width: 40, height: 20 },
      { width: 300, height: 60 },
      viewport,
    );
    expect(right.left).toBeGreaterThanOrEqual(8);
    expect(right.left + 300).toBeLessThanOrEqual(viewport.width - 8);
  });
});
