import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { CollapsibleCard } from "@/components/collapsible-card";
import { GuideWizard } from "@/components/guide/guide-wizard";
import { SectionNav } from "@/components/journal/section-nav";
import { ShortlistTable, type ShortlistRow } from "@/components/shortlist/shortlist-table";
import { ShortlistView } from "@/components/shortlist/shortlist-view";
import { findSectionFocusTarget, focusElement } from "@/lib/focus";
import common from "@/messages/en/common.json";
import guide from "@/messages/en/guide.json";
import home from "@/messages/en/home.json";
import journals from "@/messages/en/journals.json";
import shortlist from "@/messages/en/shortlist.json";

const recommendJournalsMock = vi.fn();
let shortlistEntries: { issnL: string; title: string; addedAt: string }[] = [];
const shortlistListeners = new Set<() => void>();

function setShortlistEntries(next: { issnL: string; title: string; addedAt: string }[]) {
  shortlistEntries = next;
  for (const listener of shortlistListeners) listener();
}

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

vi.mock("@/hooks/use-site-meta", () => ({
  useSiteMeta: () => ({
    name: "University of Twente",
    short: "UT",
    windowStart: 2020,
    libraryUrl: "https://example.org",
    oaGuideUrl: "https://example.org",
    supportEmail: "oa@example.org",
    adminContact: null,
    researchPortalUrl: "https://example.org",
  }),
}));

vi.mock("@/hooks/use-year-filter", () => ({
  useYearRange: () => ({ year_from: undefined, year_to: undefined }),
}));

vi.mock("@/hooks/use-api", () => ({
  useFunders: () => ({ data: { items: [] }, isPending: false, isFetching: false }),
  useJournalBatch: (issnLs: string[]) => ({
    data: {
      items: issnLs.map((issnL) => ({
        issn_l: issnL,
        title: `Journal ${issnL}`,
        publisher_name: "Test Publisher",
        publisher_canonical: null,
        deal_covered: false,
        deal_cap_reached: false,
        deals: [],
        oa_type: "gold",
        is_oa: true,
        apc_source: null,
        apc_price: null,
        apc_currency: null,
        apc_low: null,
        apc_high: null,
        works: 5,
        is_in_doaj: true,
        green_oa: null,
      })),
      missing: [],
    },
    isError: false,
    error: null,
    refetch: vi.fn(),
  }),
}));

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return {
    ...actual,
    recommendJournals: (...args: unknown[]) => recommendJournalsMock(...args),
  };
});

vi.mock("@/lib/shortlist", async () => {
  const React = await import("react");
  const actual = await vi.importActual<typeof import("@/lib/shortlist")>("@/lib/shortlist");
  return {
    ...actual,
    useShortlist: () =>
      React.useSyncExternalStore(
        (cb) => {
          shortlistListeners.add(cb);
          return () => shortlistListeners.delete(cb);
        },
        () => shortlistEntries,
        () => shortlistEntries,
      ),
    removeJournal: (_inst: string, issnL: string) => {
      setShortlistEntries(shortlistEntries.filter((e) => e.issnL !== issnL));
    },
    clearShortlist: () => {
      setShortlistEntries([]);
    },
  };
});

const MESSAGES = { common, guide, home, journals, shortlist };

beforeEach(() => {
  localStorage.clear();
  shortlistEntries = [];
  recommendJournalsMock.mockReset();
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal(
    "IntersectionObserver",
    class {
      observe() {}
      disconnect() {}
      unobserve() {}
    },
  );
  vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
    cb(0);
    return 1;
  });
  vi.spyOn(window, "cancelAnimationFrame").mockImplementation(() => {});
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("lib/focus", () => {
  it("applies tabindex=-1 only to non-interactive elements and never sets positive tabIndex", () => {
    const heading = document.createElement("h2");
    heading.textContent = "Section";
    const button = document.createElement("button");
    button.textContent = "Toggle";
    document.body.append(heading, button);

    focusElement(heading);
    expect(heading).toHaveAttribute("tabindex", "-1");
    expect(document.activeElement).toBe(heading);

    focusElement(button);
    expect(button).not.toHaveAttribute("tabindex");
    expect(document.activeElement).toBe(button);

    heading.remove();
    button.remove();
  });

  it("prefers an interactive heading toggle button over a plain heading", () => {
    const section = document.createElement("section");
    const h2 = document.createElement("h2");
    const btn = document.createElement("button");
    btn.type = "button";
    h2.append(btn);
    section.append(h2);
    expect(findSectionFocusTarget(section)).toBe(btn);
  });
});

describe("SectionNav focus transitions", () => {
  it("opens collapsed CollapsibleCard and moves focus on desktop link click and mobile select change", () => {
    render(
      <NextIntlClientProvider locale="en" messages={MESSAGES}>
        <SectionNav
          sections={[
            { id: "overview", label: "Overview" },
            { id: "authors", label: "Authors" },
          ]}
        />
        <section id="overview">
          <h2>Overview heading</h2>
        </section>
        <CollapsibleCard id="authors" title="Authors section" defaultOpen={false}>
          <p>Author rows</p>
        </CollapsibleCard>
      </NextIntlClientProvider>,
    );

    const authorsToggle = screen.getByRole("button", { name: /Authors section/i });
    expect(authorsToggle).toHaveAttribute("aria-expanded", "false");

    // Desktop link click opens the collapsed card and focuses its toggle button.
    const desktopLink = screen.getByRole("link", { name: "Authors" });
    fireEvent.click(desktopLink);
    expect(authorsToggle).toHaveAttribute("aria-expanded", "true");
    expect(document.activeElement).toBe(authorsToggle);

    // Mobile select jump moves focus to the plain section heading with tabindex=-1.
    const mobileSelect = screen.getByRole("combobox", { name: journals.nav.sections });
    fireEvent.change(mobileSelect, { target: { value: "overview" } });
    const overviewHeading = screen.getByRole("heading", { name: "Overview heading" });
    expect(overviewHeading).toHaveAttribute("tabindex", "-1");
    expect(document.activeElement).toBe(overviewHeading);
  });
});

describe("GuideWizard focus transitions", () => {
  it("skips focus on initial mount and moves focus across Next, Back, Stepper, Submit, and Start Over", async () => {
    recommendJournalsMock.mockResolvedValue({
      candidate_pool_size: 100,
      strict_match_count: 2,
      funder_policy_structured: false,
      diamond_alternatives: [],
      recommendations: [],
      alternatives: [],
      ranking_factors: [],
    });

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <NextIntlClientProvider locale="en" messages={MESSAGES}>
          <GuideWizard />
        </NextIntlClientProvider>
      </QueryClientProvider>,
    );

    const step1Heading = screen.getByRole("heading", { level: 2, name: guide.manuscript.heading });
    expect(document.activeElement).not.toBe(step1Heading);

    // Fill manuscript title so Next is enabled.
    const titleInput = screen.getByLabelText(guide.manuscript.titleLabel);
    fireEvent.change(titleInput, {
      target: { value: "A sufficiently long manuscript title about open access publishing" },
    });

    // Next -> Step 2 heading receives focus.
    fireEvent.click(screen.getByRole("button", { name: guide.steps.next }));
    const step2Heading = screen.getByRole("heading", { level: 2, name: guide.funder.heading });
    expect(step2Heading).toHaveAttribute("tabindex", "-1");
    expect(document.activeElement).toBe(step2Heading);

    // Back -> Step 1 heading receives focus.
    fireEvent.click(screen.getByRole("button", { name: guide.steps.back }));
    const returnedStep1 = screen.getByRole("heading", { level: 2, name: guide.manuscript.heading });
    expect(document.activeElement).toBe(returnedStep1);

    // Stepper jump to Step 2, then Next to Step 3 and Step 4.
    fireEvent.click(screen.getByRole("button", { name: new RegExp(guide.steps.funder, "i") }));
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { level: 2, name: guide.funder.heading }),
    );
    fireEvent.click(screen.getByRole("button", { name: guide.steps.next }));
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { level: 2, name: guide.budget.heading }),
    );
    fireEvent.click(screen.getByRole("button", { name: guide.steps.next }));
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { level: 2, name: guide.preferences.heading }),
    );

    // Submit -> GuideResults heading receives focus.
    fireEvent.click(screen.getByRole("button", { name: guide.steps.submit }));
    await waitFor(() => {
      const resultsHeading = screen.getByRole("heading", { level: 2, name: guide.results.heading });
      expect(resultsHeading).toHaveAttribute("tabindex", "-1");
      expect(document.activeElement).toBe(resultsHeading);
    });

    // Start Over -> Step 1 heading receives focus.
    fireEvent.click(screen.getByRole("button", { name: guide.results.startOver }));
    expect(document.activeElement).toBe(
      screen.getByRole("heading", { level: 2, name: guide.manuscript.heading }),
    );
  });
});

describe("Shortlist focus transitions", () => {
  it("moves focus to the next row, previous row if last, and empty-state heading when empty", async () => {
    setShortlistEntries([
      { issnL: "1111-1111", title: "Journal 1111-1111", addedAt: "2026-01-01T00:00:00Z" },
      { issnL: "2222-2222", title: "Journal 2222-2222", addedAt: "2026-01-01T00:00:00Z" },
      { issnL: "3333-3333", title: "Journal 3333-3333", addedAt: "2026-01-01T00:00:00Z" },
    ]);

    render(
      <NextIntlClientProvider locale="en" messages={MESSAGES}>
        <ShortlistView shared={false} sharedIssnLs={[]} />
      </NextIntlClientProvider>,
    );

    // Remove first row -> focus moves to second row's remove button.
    const remove1 = await screen.findByRole("button", {
      name: "Remove Journal 1111-1111 from the shortlist",
    });
    fireEvent.click(remove1);
    const remove2 = screen.getByRole("button", {
      name: "Remove Journal 2222-2222 from the shortlist",
    });
    expect(document.activeElement).toBe(remove2);

    // Remove last row (3333-3333) -> focus falls back to previous row's remove button (2222-2222).
    const remove3 = screen.getByRole("button", {
      name: "Remove Journal 3333-3333 from the shortlist",
    });
    fireEvent.click(remove3);
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Remove Journal 2222-2222 from the shortlist" }),
    );

    // Remove final remaining row -> focus moves to EmptyState heading.
    fireEvent.click(
      screen.getByRole("button", { name: "Remove Journal 2222-2222 from the shortlist" }),
    );
    const emptyHeading = await screen.findByRole("heading", {
      level: 2,
      name: shortlist.empty.title,
    });
    expect(emptyHeading).toHaveAttribute("tabindex", "-1");
    expect(document.activeElement).toBe(emptyHeading);
  });

  it("does not steal focus on initial empty render", async () => {
    setShortlistEntries([]);
    render(
      <NextIntlClientProvider locale="en" messages={MESSAGES}>
        <ShortlistView shared={false} sharedIssnLs={[]} />
      </NextIntlClientProvider>,
    );
    const emptyHeading = await screen.findByRole("heading", {
      level: 2,
      name: shortlist.empty.title,
    });
    expect(document.activeElement).not.toBe(emptyHeading);
  });

  it("also moves focus between rows when ShortlistTable is used directly", () => {
    const initialRows: ShortlistRow[] = [
      { issnL: "1000-0001", savedTitle: "First", addedAt: null, item: null },
      { issnL: "2000-0002", savedTitle: "Second", addedAt: null, item: null },
    ];
    let currentRows = initialRows;
    const { rerender } = render(
      <NextIntlClientProvider locale="en" messages={MESSAGES}>
        <ShortlistTable
          rows={currentRows}
          inst="ut"
          onRemove={(row) => {
            currentRows = currentRows.filter((r) => r.issnL !== row.issnL);
          }}
        />
      </NextIntlClientProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Remove First from the shortlist" }));
    act(() => {
      rerender(
        <NextIntlClientProvider locale="en" messages={MESSAGES}>
          <ShortlistTable rows={currentRows} inst="ut" onRemove={() => {}} />
        </NextIntlClientProvider>,
      );
    });
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Remove Second from the shortlist" }),
    );
  });
});
