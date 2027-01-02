import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { NextIntlClientProvider } from "next-intl";
import { render, screen, cleanup } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { FIT_TIER, FunderFitCard } from "@/components/journal/funder-fit-card";
import { fetchJournalCompliance } from "@/lib/api";
import journals from "@/messages/en/journals.json";

vi.mock("@/lib/api", () => ({ fetchJournalCompliance: vi.fn() }));

const mockFetch = vi.mocked(fetchJournalCompliance);

const funder = { id: 459, name: "NWO" };

const fit = {
  status: "compliant",
  reasons: ["Stored fit reason from the nightly harvest"],
} as never;

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={{ journals }}>
        <FunderFitCard fit={fit} funder={funder} inst="ut" issnL="1234-5678" />
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  mockFetch.mockReset();
  mockFetch.mockReturnValue(new Promise(() => {}));
});

describe("FunderFitCard", () => {
  it("shows one verdict and one reason list once compliance has loaded", async () => {
    mockFetch.mockResolvedValue({
      overall_status: "compliant",
      reason: "Live engine reason for this journal",
      routes: [],
      fallbacks: [],
    } as never);
    renderCard();
    expect(await screen.findByText("Live engine reason for this journal")).toBeInTheDocument();
    expect(screen.getByText("NWO")).toBeInTheDocument();
    // The stored fit verdict and its reasons stay out of the loaded view.
    expect(screen.queryByText("Policy of NWO: Compliant")).not.toBeInTheDocument();
    expect(
      screen.queryByText("Stored fit reason from the nightly harvest"),
    ).not.toBeInTheDocument();
  });

  it("shows no verdict while compliance is loading", () => {
    renderCard();
    expect(
      screen.getByText("Checking this journal against the funder's policy."),
    ).toBeInTheDocument();
    expect(screen.queryByText("Policy of NWO: Compliant")).not.toBeInTheDocument();
    expect(
      screen.queryByText("Stored fit reason from the nightly harvest"),
    ).not.toBeInTheDocument();
  });

  it("falls back to the stored fit verdict when compliance fails", async () => {
    mockFetch.mockRejectedValue(new Error("502"));
    renderCard();
    expect(await screen.findByText("Policy of NWO: Compliant")).toBeInTheDocument();
    expect(screen.getByText("Stored fit reason from the nightly harvest")).toBeInTheDocument();
  });

  it("uses WCAG AA amber-700 token classes for check and cannot tell states", async () => {
    expect(FIT_TIER.check.color).toBe("text-amber-700 dark:text-amber-400");

    mockFetch.mockResolvedValue({
      overall_status: "cannot tell",
      reason: "Additional author confirmation needed",
      routes: [],
      fallbacks: [],
    } as never);
    renderCard();

    const status = await screen.findByText(journals.funderFit.cannotTell);
    expect(status).toHaveClass("text-amber-700", "dark:text-amber-400");
    expect(status).not.toHaveClass("text-amber-600");
  });
});
