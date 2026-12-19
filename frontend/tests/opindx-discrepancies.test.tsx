import { cleanup, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { OpindxDiscrepanciesPanel } from "@/components/admin/opindx-discrepancies-table";
import { adminGet } from "@/lib/admin";
import type * as AdminModule from "@/lib/admin";
import type { OpindxDiscrepancyPage } from "@/lib/admin";
import admin from "@/messages/en/admin.json";

// The panel fetches through useAdminResource; the transport is the seam.
vi.mock("@/lib/admin", async (importOriginal) => ({
  ...(await importOriginal<typeof AdminModule>()),
  adminGet: vi.fn(),
}));

const mockedGet = vi.mocked(adminGet);

const page: OpindxDiscrepancyPage = {
  score_year: 2025,
  total: 2,
  items: [
    {
      issn_l: "1234-5678",
      title: "Journal of Tests",
      openalex_id: "https://openalex.org/S1",
      canonical_journal_key: "oa:S1",
      score_year: 2025,
      field: "open_access",
      level: "conflict",
      chosen: ["openalex"],
      chosen_value: true,
      values: { opindx: false, openalex: true },
      dissent: ["opindx"],
    },
    {
      issn_l: null,
      title: null,
      openalex_id: "https://openalex.org/S2",
      canonical_journal_key: "oa:S2",
      score_year: 2025,
      field: "publisher",
      level: "minor",
      chosen: [],
      chosen_value: null,
      values: { opindx: "Opindx Press", openalex: "OpenAlex Press" },
      dissent: [],
    },
  ],
  agreement: [],
};

function renderPanel() {
  return render(
    <NextIntlClientProvider locale="en" messages={{ admin }}>
      <OpindxDiscrepanciesPanel inst="rug" token="t" onUnauthorized={() => {}} />
    </NextIntlClientProvider>,
  );
}

describe("<OpindxDiscrepanciesPanel>", () => {
  beforeEach(() => {
    mockedGet.mockReset();
  });
  afterEach(cleanup);

  it("lists journal, ISSN, both values and the dissenting source", async () => {
    mockedGet.mockResolvedValue(page);
    renderPanel();

    expect(mockedGet).toHaveBeenCalledWith("/opindx-discrepancies", "t");
    expect(await screen.findByText("2 disagreements")).toBeInTheDocument();
    expect(screen.getByText(/for score year 2025\./)).toBeInTheDocument();

    const link = screen.getByRole("link", { name: "Journal of Tests" });
    expect(link).toHaveAttribute("href", "/rug/journals/1234-5678");
    expect(screen.getByText("1234-5678")).toBeInTheDocument();

    // Both sides' values with source labels; the fusion's pick is marked.
    expect(screen.getByText("No")).toBeInTheDocument();
    expect(screen.getByText("Yes")).toBeInTheDocument();
    expect(screen.getByText("(kept)")).toBeInTheDocument();
    expect(screen.getByText("Disagrees: Opindx")).toBeInTheDocument();

    // No ISSN or title: the canonical key and stored field name show as-is.
    expect(screen.getByText("oa:S2")).toBeInTheDocument();
    expect(screen.getByText("publisher")).toBeInTheDocument();
    expect(screen.getByText("Opindx Press")).toBeInTheDocument();
  });

  it("shows the empty state when the year has no disagreements", async () => {
    mockedGet.mockResolvedValue({ score_year: 2025, total: 0, items: [], agreement: [] });
    renderPanel();

    expect(
      await screen.findByText("No Opindx disagreements for this score year."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("shows the load failure instead of a table", async () => {
    mockedGet.mockRejectedValue(new Error("boom"));
    renderPanel();

    expect(
      await screen.findByText("Could not load opindx discrepancies (boom)."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});
