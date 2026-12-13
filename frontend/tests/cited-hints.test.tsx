import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { readCitedParams } from "@/components/cited/cited-params";
import { JournalsTab } from "@/components/cited/journals-tab";
import { OaView } from "@/components/cited/oa-view";
import type { CitedJournalRow, CitedOaTrendPoint } from "@/lib/api";
import cited from "@/messages/en/cited.json";
import citedUnits from "@/messages/en/citedUnits.json";
import charts from "@/messages/en/charts.json";
import common from "@/messages/en/common.json";

vi.mock("@/hooks/use-site-meta", () => ({
  useSiteMeta: () => ({ short: "UT", name: "University" }),
}));

const journalRow = {
  source_id: "s1",
  issn_l: "0273-1177",
  name: "Remote Sensing of Environment",
  source_type: "journal",
  publisher_id: "p1",
  publisher_name: "Elsevier",
  references: 500,
  share: 0.1,
  needs_access: 100,
  needs_access_share: 0.2,
  needs_access_uncovered: 40,
  needs_access_uncovered_share: 0.08,
  oa: { gold: 30, hybrid: 10, diamond: 0, bronze: 5, green: 20, closed: 25, unknown: 10 },
  in_deal: 60,
  in_deal_share: 0.12,
  deal: null,
  read_deal_name: null,
  in_read: 30,
  in_read_share: 0.06,
  citing_authors: 200,
  median_age: 8,
  trend: { years: [2023, 2024, 2025], values: [10, 12, 9] },
  in_app: true,
  citing_works: 50,
  relative_share: null,
} as unknown as CitedJournalRow;

const journals = {
  data: { total: 1, rows: [journalRow] },
  isPending: false,
  isFetching: false,
  isError: false,
  error: null,
  refetch: vi.fn(),
};

const trendPoints: CitedOaTrendPoint[] = [2023, 2024, 2025, 2026].map((year) => ({
  year,
  references: 100,
  known: 90,
  oa: { gold: 30, hybrid: 10, diamond: 5, bronze: 5, green: 20, closed: 20, unknown: 10 },
  needs_read: 30,
  needs_uncovered: 20,
}));

const trend = {
  data: {
    axis: "citing",
    years: [2023, 2024, 2025, 2026],
    earlier: 0,
    series: trendPoints,
    rows: [],
  },
  isPending: false,
  isFetching: false,
  isError: false,
  error: null,
  refetch: vi.fn(),
};

vi.mock("@/hooks/use-api", () => ({
  useCitedJournals: () => journals,
  useCitedOaTrend: () => trend,
}));

function renderWithMessages(ui: ReactElement) {
  return render(
    <NextIntlClientProvider locale="en" messages={{ cited, citedUnits, charts, common }}>
      {ui}
    </NextIntlClientProvider>,
  );
}

afterEach(cleanup);

describe("JournalsTab sort headers", () => {
  it("shows the sort state and the column explainer in the focused header hint", () => {
    renderWithMessages(
      <JournalsTab
        params={readCitedParams(
          new URLSearchParams("tab=explore&view=journals&sort=uncovered&dir=desc"),
        )}
        update={vi.fn()}
      />,
    );

    const button = screen.getByRole("button", { name: "Uncovered" });
    fireEvent.focus(button);
    const tooltip = screen.getByRole("tooltip");
    expect(tooltip).toHaveTextContent(
      "References that need access under the needs-access switch and have no read agreement. The muted percentage is the share of all references.",
    );
    expect(tooltip).toHaveTextContent("Sorted Z to A, high to low. Select to reverse.");
  });

  it("marks the sorted and unsorted columns with aria-sort", () => {
    renderWithMessages(
      <JournalsTab
        params={readCitedParams(
          new URLSearchParams("tab=explore&view=journals&sort=uncovered&dir=desc"),
        )}
        update={vi.fn()}
      />,
    );

    expect(screen.getByRole("columnheader", { name: "Uncovered" })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
    expect(screen.getByRole("columnheader", { name: "Journal" })).toHaveAttribute(
      "aria-sort",
      "none",
    );
  });
});

describe("OaView chart label", () => {
  it("labels the count chart with counts, not shares", () => {
    renderWithMessages(
      <OaView
        params={readCitedParams(new URLSearchParams("tab=explore&view=oa&oaMode=count"))}
        update={vi.fn()}
      />,
    );
    expect(screen.getByRole("img", { name: /as reference counts per year/ })).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: /as a share/ })).not.toBeInTheDocument();
  });

  it("labels the share chart as a share", () => {
    renderWithMessages(
      <OaView
        params={readCitedParams(new URLSearchParams("tab=explore&view=oa"))}
        update={vi.fn()}
      />,
    );
    expect(
      screen.getByRole("img", { name: /as a share of the known references/ }),
    ).toBeInTheDocument();
  });
});
