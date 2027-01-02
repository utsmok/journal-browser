import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { CitedFilters } from "@/components/cited/filters";
import { CollapsibleCard } from "@/components/collapsible-card";
import { ReadDealsSection } from "@/components/deals-read-tab";
import { PodiumJournalCard, RunnerUpJournalRow } from "@/components/guide/result-card";
import { DealPanel } from "@/components/journal/deal-panel";
import type { DealOut, ReadDealOut, RecommendedJournal } from "@/lib/api";
import citedMessages from "@/messages/en/cited.json";
import commonMessages from "@/messages/en/common.json";
import dealsMessages from "@/messages/en/deals.json";
import guideMessages from "@/messages/en/guide.json";
import journalsMessages from "@/messages/en/journals.json";
import shortlistMessages from "@/messages/en/shortlist.json";

const mockDealsState: {
  current: DealOut[];
  archive: DealOut[];
  read: ReadDealOut[];
} = {
  current: [],
  archive: [],
  read: [],
};

vi.mock("next/navigation", () => ({
  usePathname: () => "/ut/deals",
  useParams: () => ({ inst: "ut" }),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/hooks/use-site-meta", () => ({
  useSiteMeta: () => ({
    name: "University of Twente",
    short: "UT",
    windowStart: 2020,
    windowEnd: 2025,
  }),
}));

vi.mock("@/hooks/use-institution", () => ({
  useInstitution: () => "ut",
}));

vi.mock("@/hooks/use-api", () => ({
  useDeals: (status: "current" | "archive") => ({
    data: status === "current" ? mockDealsState.current : mockDealsState.archive,
    isPending: false,
    isFetching: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  }),
  useReadDeals: () => ({
    data: mockDealsState.read,
    isPending: false,
    isFetching: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  }),
  useContractTextIndex: () => ({
    data: [],
    isPending: false,
    isFetching: false,
    isError: false,
  }),
  useLimitations: () => ({
    data: [],
    isPending: false,
    isFetching: false,
    isError: false,
  }),
}));

const messages = {
  cited: citedMessages,
  common: commonMessages,
  deals: dealsMessages,
  guide: guideMessages,
  journals: journalsMessages,
  shortlist: shortlistMessages,
};

function renderWithProviders(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={messages}>
        {ui}
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
}

const INTERACTIVE_SELECTOR =
  'a[href], button, summary, input, select, textarea, [tabindex]:not([tabindex="-1"])';

function assertNoNestedInteractiveControls(container: HTMLElement) {
  const parents = container.querySelectorAll("button, a, summary");
  for (const parent of parents) {
    const nested = parent.querySelectorAll(INTERACTIVE_SELECTOR);
    expect(
      nested.length,
      `Found nested interactive element(s) inside <${parent.tagName.toLowerCase()}>: ${parent.outerHTML}`,
    ).toBe(0);
  }
}

const sampleDeal: DealOut = {
  id: 42,
  publisher_name: "Elsevier",
  duration_text: "2024–2026",
  start_year: 2024,
  end_year: 2026,
  esac_id: "esac-42",
  summary: "National read and publish agreement.",
  conditions_text: "100% APC discount for eligible articles.",
  workflow_text: null,
  article_types_text: null,
  cap_text: "Annual cap applies.",
  cap_numbers: { "2025": 100 },
  cap_usage: [
    {
      year: 2025,
      used: 100,
      limit: 100,
      status: "reached",
      label: "Main cap",
    },
  ],
  corresponding_authors_only: true,
  needs_curation: true,
  needs_curation_reason: "Pending 2026 renewal confirmation",
  portal_journal_count: 15,
  journal_count: 120,
  per_year_oa_counts: { "2025": 80 },
  apc_n: 0,
  apc_euro_total: 0,
  contract_text_at: null,
  openaccess_nl_url: null,
  contract_url: null,
  jct_data_url: null,
  links: [],
} as unknown as DealOut;

const sampleReadDeal: ReadDealOut = {
  id: 7,
  deal_id: 42,
  name: "Elsevier ScienceDirect",
  publisher_name: "Elsevier",
  kind: "read_publish",
  evidence: "manual",
  evidence_note: "Verified from institutional license register.",
  summary: "Full-text read access to subscribed journals.",
  start_year: 2024,
  end_year: 2026,
  references_read: 1200,
  closed_read: 400,
  rules: [],
  platform_url: "https://www.sciencedirect.com",
} as unknown as ReadDealOut;

const sampleRecommendedJournal: RecommendedJournal = {
  rank: 1,
  issn_l: "0043-1354",
  title: "Water Research",
  publisher: "Elsevier",
  oa_type: "hybrid",
  deal_covered: true,
  deal_summary: { cap_reached: false },
  funder_fit: null,
  similarity: 0.87,
  estimated_cost_label: "€0 under UT deal",
  summary: "Strong topical fit with full APC coverage under the national agreement.",
  reasons: [
    {
      kind: "deal",
      tone: "positive",
      label: "Covered by UT deal",
      detail: "100% APC waiver for UT corresponding authors.",
    },
  ],
  works: 34,
  topics: ["Water Science", "Environmental Engineering"],
  relaxed_note: null,
} as unknown as RecommendedJournal;

afterEach(() => {
  cleanup();
  mockDealsState.current = [];
  mockDealsState.archive = [];
  mockDealsState.read = [];
});

describe("CollapsibleCard headerActions slot", () => {
  it("renders headerActions outside the toggle button and preserves toggle & jump behavior", () => {
    const onOpenChange = vi.fn();
    const onAction = vi.fn();
    const { container } = render(
      <CollapsibleCard
        id="sample-card"
        title="Sample Section"
        count={12}
        defaultOpen={false}
        onOpenChange={onOpenChange}
        headerActions={
          <button type="button" onClick={onAction}>
            Action trigger
          </button>
        }
      >
        <p>Card body</p>
      </CollapsibleCard>,
    );

    assertNoNestedInteractiveControls(container);

    const toggle = screen.getByRole("button", { name: /Sample Section/i });
    const actionBtn = screen.getByRole("button", { name: "Action trigger" });
    expect(toggle).not.toContainElement(actionBtn);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveAttribute("aria-controls", "sample-card-content");

    // Clicking a sibling header action must not toggle the card.
    fireEvent.click(actionBtn);
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(onOpenChange).not.toHaveBeenCalled();

    // Clicking the toggle button opens the card.
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(onOpenChange).toHaveBeenCalledWith(true);

    // Closing then dispatching jb-open-section reopens it.
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent(window, new CustomEvent("jb-open-section", { detail: "sample-card" }));
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });
});

describe("Deal card callers have no nested interactive controls", () => {
  it("renders DealPanel badges and hints as siblings outside the toggle button", () => {
    const { container } = renderWithProviders(
      <DealPanel id="deal-panel-42" deal={sampleDeal} attribution={{ source: "JCT" }} />,
    );

    assertNoNestedInteractiveControls(container);

    const toggle = screen.getByRole("button", { name: "Elsevier" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");

    const correspondingBadge = screen.getByText(journalsMessages.deal.correspondingOnly);
    expect(toggle).not.toContainElement(correspondingBadge);
    fireEvent.click(correspondingBadge);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });

  it("renders ReadDealCard publishing deal button as a sibling that does not toggle the card", () => {
    mockDealsState.read = [sampleReadDeal];
    const onOpenPublishingDeal = vi.fn();
    const { container } = renderWithProviders(
      <ReadDealsSection onOpenPublishingDeal={onOpenPublishingDeal} />,
    );

    assertNoNestedInteractiveControls(container);

    const toggle = screen.getByRole("button", { name: "Elsevier ScienceDirect" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");

    const dealLinkBtn = screen.getByRole("button", { name: dealsMessages.read.dealLink });
    expect(toggle).not.toContainElement(dealLinkBtn);

    fireEvent.click(dealLinkBtn);
    expect(onOpenPublishingDeal).toHaveBeenCalledWith(42);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });

  it("renders DealCard badges and SourceNote outside the toggle button on the deals page", async () => {
    mockDealsState.current = [sampleDeal];
    const { default: DealsPageClient } = await import("@/app/(site)/[inst]/deals/page-client");
    const { container } = renderWithProviders(<DealsPageClient initialTab="current" />);

    assertNoNestedInteractiveControls(container);

    const card = document.getElementById("deal-42") as HTMLElement;
    expect(card).toBeInTheDocument();

    const toggle = within(card).getByRole("button", { name: "Elsevier" });
    expect(toggle).toHaveAttribute("aria-expanded", "true");

    const portalInfoBtn = within(card).getByRole("button", {
      name: /More about 15 journals via the ISSN Portal/i,
    });
    expect(toggle).not.toContainElement(portalInfoBtn);

    fireEvent.click(portalInfoBtn);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
  });
});

describe("Guide result cards render single links without nested buttons", () => {
  it("renders PodiumJournalCard View details as a single link with no descendant button", () => {
    const { container } = renderWithProviders(
      <PodiumJournalCard journal={sampleRecommendedJournal} inst="ut" instLabel="UT" featured />,
    );

    assertNoNestedInteractiveControls(container);

    const detailsLink = screen.getByRole("link", { name: guideMessages.results.viewDetails });
    expect(detailsLink).toHaveAttribute("href", "/ut/journals/0043-1354");
    expect(detailsLink.querySelector("button")).toBeNull();
  });

  it("renders RunnerUpJournalRow View details as a single link with no descendant button", () => {
    const { container } = renderWithProviders(
      <RunnerUpJournalRow
        journal={{ ...sampleRecommendedJournal, rank: 4 }}
        inst="ut"
        instLabel="UT"
      />,
    );

    assertNoNestedInteractiveControls(container);

    const detailsLink = screen.getByRole("link", { name: guideMessages.results.viewDetails });
    expect(detailsLink).toHaveAttribute("href", "/ut/journals/0043-1354");
    expect(detailsLink.querySelector("button")).toBeNull();
  });
});

describe("CitedFilters Read filter disclosure", () => {
  it("renders InfoTip as a sibling of the disclosure button and toggles independently", () => {
    const { container } = renderWithProviders(
      <CitedFilters
        facets={
          {
            pub: [],
            imprint: [],
            src: [],
            stype: [],
            wtype: [],
            oa: [],
            lic: [],
            field: [],
            lang: [],
            ctype: [],
            units: [],
            deal: [
              { value: "yes", label: "Yes", count: 10 },
              { value: "no", label: "No", count: 5 },
            ],
            read: [
              { value: "yes", label: "Yes", count: 8 },
              { value: "no", label: "No", count: 7 },
            ],
          } as never
        }
        params={{ filters: {} } as never}
        completeMax={2025}
        onChange={vi.fn()}
      />,
    );

    assertNoNestedInteractiveControls(container);

    const readGroup = screen.getByRole("group", { name: citedMessages.filters.read });
    expect(readGroup.querySelector("summary")).toBeNull();

    const disclosureBtn = within(readGroup).getByRole("button", {
      name: citedMessages.filters.read,
    });
    const infoTipBtn = within(readGroup).getByRole("button", {
      name: `More about ${citedMessages.filters.read}`,
    });

    expect(disclosureBtn).not.toContainElement(infoTipBtn);
    expect(disclosureBtn).toHaveAttribute("aria-expanded", "true");
    const panelId = disclosureBtn.getAttribute("aria-controls");
    expect(panelId).toBeTruthy();
    const panel = document.getElementById(panelId as string) as HTMLElement;
    expect(panel).toBeInTheDocument();
    expect(panel).not.toHaveClass("hidden");

    // Clicking InfoTip does not toggle the Read filter disclosure.
    fireEvent.click(infoTipBtn);
    expect(disclosureBtn).toHaveAttribute("aria-expanded", "true");
    expect(panel).not.toHaveClass("hidden");

    // Clicking the disclosure button collapses and expands the Read filter options.
    fireEvent.click(disclosureBtn);
    expect(disclosureBtn).toHaveAttribute("aria-expanded", "false");
    expect(panel).toHaveClass("hidden");

    fireEvent.click(disclosureBtn);
    expect(disclosureBtn).toHaveAttribute("aria-expanded", "true");
    expect(panel).not.toHaveClass("hidden");
  });
});
