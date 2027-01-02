import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { ThemeToggle } from "@/components/theme-toggle";
import common from "@/messages/en/common.json";

function renderToggle() {
  return render(
    <NextIntlClientProvider locale="en" messages={{ common }}>
      <ThemeToggle />
    </NextIntlClientProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  document.documentElement.classList.remove("dark");
  vi.stubGlobal(
    "matchMedia",
    vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  );
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ThemeToggle", () => {
  it("announces the current mode and next-mode action while containing the visible mobile label", () => {
    renderToggle();

    const button = screen.getByRole("button", {
      name: "Theme: system. Switch to light mode",
    });
    expect(button).toHaveAttribute("title", "Theme: system. Switch to light mode");
    expect(button).toHaveTextContent("Theme: system");
    expect(button.getAttribute("aria-label")).toContain(button.textContent ?? "");

    // system -> light
    fireEvent.click(button);
    expect(button).toHaveAccessibleName("Theme: light. Switch to dark mode");
    expect(button).toHaveAttribute("title", "Theme: light. Switch to dark mode");
    expect(button).toHaveTextContent("Theme: light");
    expect(button.getAttribute("aria-label")).toContain(button.textContent ?? "");
    expect(localStorage.getItem("jb-theme")).toBe("light");

    // light -> dark
    fireEvent.click(button);
    expect(button).toHaveAccessibleName("Theme: dark. Switch to system theme");
    expect(button).toHaveAttribute("title", "Theme: dark. Switch to system theme");
    expect(button).toHaveTextContent("Theme: dark");
    expect(button.getAttribute("aria-label")).toContain(button.textContent ?? "");
    expect(localStorage.getItem("jb-theme")).toBe("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);

    // dark -> system
    fireEvent.click(button);
    expect(button).toHaveAccessibleName("Theme: system. Switch to light mode");
    expect(button).toHaveAttribute("title", "Theme: system. Switch to light mode");
    expect(button).toHaveTextContent("Theme: system");
    expect(button.getAttribute("aria-label")).toContain(button.textContent ?? "");
    expect(localStorage.getItem("jb-theme")).toBe("system");
  });

  it("initializes from a stored theme mode in localStorage", () => {
    localStorage.setItem("jb-theme", "dark");
    renderToggle();

    const button = screen.getByRole("button", {
      name: "Theme: dark. Switch to system theme",
    });
    expect(button).toHaveAttribute("title", "Theme: dark. Switch to system theme");
    expect(button).toHaveTextContent("Theme: dark");
    expect(button.getAttribute("aria-label")).toContain(button.textContent ?? "");
  });
});
