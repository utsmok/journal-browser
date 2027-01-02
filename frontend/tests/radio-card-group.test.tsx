import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { StepBudget } from "@/components/guide/step-budget";
import { StepFunder } from "@/components/guide/step-funder";
import { InstitutionProvider } from "@/hooks/use-institution";
import * as api from "@/lib/api";
import type { BudgetMode } from "@/lib/api";
import common from "@/messages/en/common.json";
import guide from "@/messages/en/guide.json";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function FunderHarness({ initial = false }: { initial?: boolean }) {
  const [hasFunder, setHasFunder] = React.useState(initial);
  const qc = React.useMemo(
    () => new QueryClient({ defaultOptions: { queries: { retry: false } } }),
    [],
  );
  return (
    <QueryClientProvider client={qc}>
      <NextIntlClientProvider locale="en" messages={{ common, guide }}>
        <InstitutionProvider code="ut">
          <StepFunder
            hasFunder={hasFunder}
            funder={null}
            instLabel="UT"
            onSetHasFunder={setHasFunder}
            onSelectFunder={vi.fn()}
          />
        </InstitutionProvider>
      </NextIntlClientProvider>
    </QueryClientProvider>
  );
}

function BudgetHarness({ initial = "none" }: { initial?: BudgetMode }) {
  const [budgetMode, setBudgetMode] = React.useState<BudgetMode>(initial);
  return (
    <NextIntlClientProvider locale="en" messages={{ common, guide }}>
      <StepBudget
        budgetMode={budgetMode}
        maxApcEur={2000}
        instLabel="UT"
        onChangeBudgetMode={setBudgetMode}
        onChangeMaxApc={vi.fn()}
      />
    </NextIntlClientProvider>
  );
}

describe("RadioCardGroup in StepFunder and StepBudget", () => {
  it("applies roving tabIndex and wrapping arrow-key navigation in StepFunder", () => {
    vi.spyOn(api, "apiGet").mockResolvedValue({ items: [] });
    render(<FunderHarness initial={false} />);

    const group = screen.getByRole("radiogroup", {
      name: guide.funder.heading,
    });
    expect(group).toBeInTheDocument();

    const radios = screen.getAllByRole("radio");
    expect(radios).toHaveLength(2);
    expect(radios[0]).toHaveAttribute("aria-checked", "false");
    expect(radios[0]).toHaveAttribute("tabindex", "-1");
    expect(radios[1]).toHaveAttribute("aria-checked", "true");
    expect(radios[1]).toHaveAttribute("tabindex", "0");

    radios[1].focus();
    // ArrowRight wraps from last to first
    fireEvent.keyDown(radios[1], { key: "ArrowRight" });
    expect(radios[0]).toHaveAttribute("aria-checked", "true");
    expect(radios[0]).toHaveAttribute("tabindex", "0");
    expect(radios[1]).toHaveAttribute("aria-checked", "false");
    expect(radios[1]).toHaveAttribute("tabindex", "-1");
    expect(document.activeElement).toBe(radios[0]);

    // ArrowUp wraps from first to last
    fireEvent.keyDown(radios[0], { key: "ArrowUp" });
    expect(radios[1]).toHaveAttribute("aria-checked", "true");
    expect(radios[1]).toHaveAttribute("tabindex", "0");
    expect(document.activeElement).toBe(radios[1]);
  });

  it("navigates all four budget options with ArrowDown, ArrowLeft, Home, and End", () => {
    render(<BudgetHarness initial="none" />);

    const radios = screen.getAllByRole("radio");
    expect(radios).toHaveLength(4);
    expect(radios[0]).toHaveAttribute("tabindex", "0");
    expect(radios[1]).toHaveAttribute("tabindex", "-1");
    expect(radios[2]).toHaveAttribute("tabindex", "-1");
    expect(radios[3]).toHaveAttribute("tabindex", "-1");

    radios[0].focus();
    fireEvent.keyDown(radios[0], { key: "ArrowDown" });
    expect(radios[1]).toHaveAttribute("aria-checked", "true");
    expect(radios[1]).toHaveAttribute("tabindex", "0");
    expect(document.activeElement).toBe(radios[1]);

    fireEvent.keyDown(radios[1], { key: "End" });
    expect(radios[3]).toHaveAttribute("aria-checked", "true");
    expect(document.activeElement).toBe(radios[3]);

    fireEvent.keyDown(radios[3], { key: "ArrowLeft" });
    expect(radios[2]).toHaveAttribute("aria-checked", "true");
    expect(document.activeElement).toBe(radios[2]);

    fireEvent.keyDown(radios[2], { key: "Home" });
    expect(radios[0]).toHaveAttribute("aria-checked", "true");
    expect(document.activeElement).toBe(radios[0]);
  });

  it("uses --input border token on unselected radio cards and circular indicators", () => {
    render(<BudgetHarness initial="none" />);

    const radios = screen.getAllByRole("radio");
    const unselected = radios.filter((radio) => radio.getAttribute("aria-checked") === "false");
    expect(unselected.length).toBeGreaterThan(0);

    for (const radio of unselected) {
      expect(radio).toHaveClass("border-[var(--input)]");
      expect(radio).not.toHaveClass("border-[var(--border)]");
      const circle = radio.querySelector("span.rounded-full");
      expect(circle).not.toBeNull();
      expect(circle).toHaveClass("border-[var(--input)]");
      expect(circle).not.toHaveClass("border-[var(--border)]");
    }
  });
});
