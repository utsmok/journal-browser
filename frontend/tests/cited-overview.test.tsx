import { cleanup, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { OverviewView } from "@/components/cited/overview-view";
import { readCitedParams } from "@/components/cited/cited-params";
import cited from "@/messages/en/cited.json";
import charts from "@/messages/en/charts.json";
import common from "@/messages/en/common.json";
import type { CitedOaTrendPoint } from "@/lib/api";
import type { CitedSummaryResponse } from "@/lib/api";

vi.mock("@/hooks/use-site-meta", () => ({
  useSiteMeta: () => ({ short: "UT", name: "University" }),
}));

const series: CitedOaTrendPoint[] = [2023, 2024, 2025, 2026].map((year) => ({
  year,
  references: 100,
  known: 90,
  oa: { gold: 30, hybrid: 10, diamond: 5, bronze: 5, green: 20, closed: 20, unknown: 10 },
  needs_read: 30,
  needs_uncovered: 20,
}));

const trend = {
  data: { axis: "citing", years: [2023, 2024, 2025, 2026], earlier: 0, series, rows: [] },
  isPending: false,
  isFetching: false,
  isError: false,
  error: null,
  refetch: vi.fn(),
};

vi.mock("@/hooks/use-api", () => ({
  useCitedOaTrend: () => trend,
}));

const summary = {
  coverage: { citing_works_with_refs: 5000, from_year: 2019 },
  totals: {
    unit: "citing",
    count: 3000,
    cited_works: 120000,
    publishers: 800,
    needs_access: 80,
    needs_access_share: 0.8,
    needs_access_covered: 50,
    needs_access_uncovered: 30,
    needs_access_uncovered_share: 0.375,
    in_deal: 55,
    in_deal_share: 0.55,
    in_read: 50,
    in_read_share: 0.5,
    oa: { gold: 20, hybrid: 10, diamond: 0, bronze: 10, green: 20, closed: 30, unknown: 10 },
    citing_authors: 2100,
    citing_works: 3000,
  },
  year_range: { min: 2019, max: 2026, complete_max: 2025 },
  facets: {},
  access: [
    {
      kind: "serial",
      references: 100,
      needs_access: 80,
      read_covered: 50,
      uncovered: 30,
    },
  ],
  unit_coverage: 0.9,
} as unknown as CitedSummaryResponse;

function renderOverview() {
  return render(
    <NextIntlClientProvider locale="en" messages={{ cited, charts, common }}>
      <OverviewView
        params={readCitedParams(new URLSearchParams("tab=overview"))}
        update={vi.fn()}
        summary={summary}
        completeMax={2025}
      />
    </NextIntlClientProvider>,
  );
}

afterEach(cleanup);

it("shows the open-access share of all references", () => {
  renderOverview();
  // gold 20 + hybrid 10 + bronze 10 + green 20 = 60 open references.
  const openCard = screen.getByText("Open access").closest("div");
  expect(openCard).toHaveTextContent("60");
  expect(openCard).toHaveTextContent("of all references");
});

it("marks the covered share as reader-only without agreements", () => {
  renderOverview();
  expect(
    screen.getByText(/Without read agreements these would not be readable/),
  ).toBeInTheDocument();
});

it("lists every reference in one stacked bar card", () => {
  renderOverview();
  expect(screen.getByText("All references")).toBeInTheDocument();
  expect(
    screen.getAllByText(/split into covered by a read agreement and uncovered/).length,
  ).toBeGreaterThan(0);
});

it("draws the yearly stack over all harvested years with a dashed tail", () => {
  renderOverview();
  expect(screen.getByText(/Open access and read coverage per citing year/)).toBeInTheDocument();
  expect(screen.getByText(/over 2023–2026/)).toBeInTheDocument();
  expect(screen.getByText(/The dashed segment is the incomplete citing year/)).toBeInTheDocument();
});
