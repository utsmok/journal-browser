import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type * as React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { ActiveFiltersBar } from "@/components/active-filters-bar";
import { WorkIdentitiesPanel } from "@/components/admin/work-identities-table";
import MarcoPage from "@/components/cited/marco/marco-page";
import { DetailSummaryPanel } from "@/components/detail-summary";
import { FacetGroupList } from "@/components/filter-panel";
import adminMessages from "@/messages/en/admin.json";
import citedMessages from "@/messages/en/cited.json";
import commonMessages from "@/messages/en/common.json";

vi.mock("@/hooks/use-site-meta", () => ({
  useSiteMeta: () => ({
    name: "University of Twente",
    short: "UT",
    windowStart: 2020,
    windowEnd: 2025,
  }),
}));

vi.mock("@/hooks/use-api", () => ({
  useCitedCoverage: () => ({
    data: undefined,
    isPending: false,
    isFetching: false,
    isError: false,
  }),
  useCitedJournals: () => ({
    data: undefined,
    isPending: false,
    isFetching: false,
    isError: false,
  }),
  useCitedCocitation: () => ({
    data: undefined,
    isPending: false,
    isFetching: false,
    isError: false,
  }),
}));

const WORK_IDENTITIES_PAGE = {
  items: [
    {
      institution_id: 1,
      institution_code: "ut",
      source: "openalex",
      source_pk: "doi:10.1234/example",
      work_id: "w-1",
      work_title: "Sample work",
      matched_by: "doi",
      confidence: 0.95,
      status: "candidate",
      note: null,
      updated_at: "2026-01-01T00:00:00Z",
    },
  ],
  total: 1,
};

const MOCK_ADMIN_RESOURCE = {
  data: WORK_IDENTITIES_PAGE,
  setData: vi.fn(),
  loading: false,
  error: null,
  setError: vi.fn(),
  refresh: vi.fn(),
};

vi.mock("@/hooks/use-admin-resource", () => ({
  useAdminResource: () => MOCK_ADMIN_RESOURCE,
}));

const messages = {
  admin: adminMessages,
  cited: citedMessages,
  common: commonMessages,
};

function renderWithProviders(ui: React.ReactElement) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={messages}>
        {ui}
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("Accessibility markup and ARIA regressions", () => {
  it("renders valid <dl> children without bare <div> sub-value siblings in DetailSummaryPanel", () => {
    const { container } = renderWithProviders(
      <DetailSummaryPanel
        stats={[
          { label: "Works", value: "42", sub: "2020–2025" },
          { label: "Open Access", value: "85%", sub: "36 open works" },
        ]}
      />,
    );

    const dl = container.querySelector("dl");
    expect(dl).not.toBeNull();
    const groups = dl?.querySelectorAll(":scope > div") ?? [];
    expect(groups.length).toBe(2);
    for (const group of groups) {
      const childTags = Array.from(group.children).map((el) => el.tagName);
      expect(childTags).toEqual(["DT", "DD", "DD"]);
    }
  });

  it("declares lang='nl' on the MarcoPage root container", () => {
    const { container } = renderWithProviders(<MarcoPage inst="ut" />);
    const root = container.firstElementChild;
    expect(root).not.toBeNull();
    expect(root).toHaveAttribute("lang", "nl");
  });

  it("omits prohibited aria-disabled on zero-count <span> items in FilterPanel", () => {
    renderWithProviders(
      <FacetGroupList
        groups={[
          {
            key: "oa_type",
            label: "OA type",
            defaultOpen: true,
            activeValues: [],
            values: [
              { value: "gold", label: "Gold", count: 5 },
              { value: "hybrid", label: "Hybrid", count: 3 },
              { value: "diamond", label: "Diamond", count: 0 },
            ],
          },
        ]}
        onToggle={vi.fn()}
      />,
    );

    const diamondText = screen.getByText("Diamond");
    const row = diamondText.closest("span.flex.w-full");
    expect(row).not.toBeNull();
    expect(row?.tagName).toBe("SPAN");
    expect(row).not.toHaveAttribute("aria-disabled");
  });

  it("pairs aria-label with role='region' in ActiveFiltersBar", () => {
    renderWithProviders(
      <ActiveFiltersBar
        chips={[{ id: "oa:gold", label: "Gold", onRemove: vi.fn() }]}
        onClearAll={vi.fn()}
        ariaLabel="Active filters"
      />,
    );

    const region = screen.getByRole("region", { name: "Active filters" });
    expect(region).toBeInTheDocument();
  });

  it("programmatically labels the bulk-note input in WorkIdentitiesPanel", () => {
    renderWithProviders(<WorkIdentitiesPanel token="test-token" onUnauthorized={vi.fn()} />);

    const checkbox = screen.getByRole("checkbox", {
      name: adminMessages.workIdentities.selectRow,
    });
    fireEvent.click(checkbox);

    const input = screen.getByLabelText(adminMessages.workIdentities.bulkNoteLabel);
    expect(input).toHaveAttribute("id", "work-identity-bulk-note");
  });
});
