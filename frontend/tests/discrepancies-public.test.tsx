import { cleanup, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import nextConfig from "../next.config.mjs";
import { PublicDiscrepancies } from "@/components/discrepancies/public-discrepancies";
import discrepancies from "@/messages/en/discrepancies.json";

import type { components } from "@/lib/api-types";

type Schemas = components["schemas"];
type PublicDiscrepancyPage = Schemas["PublicDiscrepancyPageOut"];

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, path: string) {
      super(`API ${status} on ${path}`);
      this.status = status;
    }
  },
  apiGet: vi.fn(),
}));

import { ApiError, apiGet } from "@/lib/api";

const PAGE: PublicDiscrepancyPage = {
  total: 1,
  items: [
    {
      issn_l: "1234-5679",
      title: "Journal of Fusion Testing",
      openalex_id: "S123456789",
      field: "in_doaj",
      level: "conflict",
      chosen: ["doaj"],
      values: { doaj: true, openalex: false },
      dissent: ["openalex"],
      fix_at: {},
    },
  ],
  groups: [{ source: "openalex", field: "in_doaj", level: "conflict", count: 1 }],
  summary: {
    generated_at: "2026-12-20T00:00:00Z",
    rows_total: 3,
    confirmed: 1,
    mismatched: 1,
    payload_missing: 1,
    by_field: {},
    by_source: {},
    unlisted_new: 0,
  },
};

function renderPage() {
  return render(
    <NextIntlClientProvider locale="en" messages={{ discrepancies }}>
      <PublicDiscrepancies />
    </NextIntlClientProvider>,
  );
}

describe("<PublicDiscrepancies>", () => {
  beforeEach(() => {
    cleanup();
    vi.mocked(apiGet).mockReset();
  });

  it("lists the verified rows with their per-source values", async () => {
    vi.mocked(apiGet).mockResolvedValue(PAGE);

    renderPage();

    expect(await screen.findByText("Journal of Fusion Testing")).toBeInTheDocument();
    expect(screen.getByText("Listed in DOAJ")).toBeInTheDocument();
    // DOAJ's value is the kept one; OpenAlex's dissent is labelled.
    expect(screen.getAllByText("Yes").length).toBeGreaterThan(0);
    expect(screen.getByText("No")).toBeInTheDocument();
    expect(screen.getByText("(kept)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy report text" })).toBeInTheDocument();
  });

  it("says how many rows are withheld and why", async () => {
    vi.mocked(apiGet).mockResolvedValue(PAGE);

    renderPage();

    const note = await screen.findByText(
      "1 of 3 listed disagreements re-checked against the stored source records 1 withheld because the source records now give different values, 1 withheld because a source record is missing",
    );
    expect(note).toBeInTheDocument();
  });

  it("shows the not-verified note while no re-check artifact exists", async () => {
    vi.mocked(apiGet).mockRejectedValue(new ApiError(404, "/public/discrepancies"));

    renderPage();

    expect(await screen.findByText("The re-check has not run yet.")).toBeInTheDocument();
  });
});

describe("next.config robots headers", () => {
  it("sends noindex for the discrepancies page and the dumps", async () => {
    const headers =
      typeof nextConfig.headers === "function"
        ? await nextConfig.headers()
        : (nextConfig.headers ?? []);
    const rules = Object.fromEntries(
      headers.map((rule: { source: string; headers: { key: string; value: string }[] }) => [
        rule.source,
        Object.fromEntries(rule.headers.map((h) => [h.key, h.value])),
      ]),
    );
    expect(rules["/ut/discrepancies"]["X-Robots-Tag"]).toBe("noindex, nofollow");
    expect(rules["/dumps/:path*"]["X-Robots-Tag"]).toBe("noindex, nofollow");
  });
});
