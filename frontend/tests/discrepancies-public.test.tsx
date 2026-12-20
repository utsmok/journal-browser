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
      rejected: {},
      fix_at: {},
      evidence: null,
      links: {},
    },
  ],
  groups: [{ source: "openalex", field: "in_doaj", level: "conflict", count: 1 }],
  summary: {
    generated_at: "2026-12-20T00:00:00Z",
    rows_total: 3,
    confirmed: 1,
    confirmed_absent: 0,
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
    // DOAJ's value is the kept one; OpenAlex's value differs from it.
    expect(screen.getAllByText("Yes").length).toBeGreaterThan(0);
    expect(screen.getByText("No")).toBeInTheDocument();
    expect(screen.getByText("(kept)")).toBeInTheDocument();
    expect(screen.getByText("(differs from the value OJB uses)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy report text" })).toBeInTheDocument();
  });

  it("shows the evidence note on a row the DOAJ journal list confirms", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      ...PAGE,
      items: [
        {
          ...PAGE.items[0],
          evidence:
            "Checked against the DOAJ journal list of 2026-11-19 (data as of 2026-12-19), which lists this journal with the kept value. The full DOAJ record is not stored.",
        },
      ],
      summary: {
        ...PAGE.summary,
        confirmed: 0,
        confirmed_absent: 1,
        mismatched: 0,
        payload_missing: 0,
      },
    });
    renderPage();
    expect(
      await screen.findByText(/DOAJ journal list of 2026-11-19/, {
        exact: false,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("The re-check confirmed 1 of 3 listed disagreements."),
    ).toBeInTheDocument();
  });

  it("says how many rows are withheld and why", async () => {
    vi.mocked(apiGet).mockResolvedValue(PAGE);

    renderPage();

    const note = await screen.findByText(
      "The re-check confirmed 1 of 3 listed disagreements. Withheld: 1 because the source records now give different values, and 1 because a source record is missing.",
    );
    expect(note).toBeInTheDocument();
  });

  it("marks a value that fails the field's check as an error, with the reason", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      ...PAGE,
      items: [
        {
          ...PAGE.items[0],
          field: "country",
          chosen: ["openalex"],
          values: { openalex: "AR", issn: "II" },
          dissent: ["issn"],
          rejected: { issn: "II is not an ISO 3166-1 country code." },
        },
      ],
    });
    renderPage();
    expect(await screen.findByText("(error)")).toBeInTheDocument();
    expect(screen.getByText("II is not an ISO 3166-1 country code.")).toBeInTheDocument();
  });

  it("says which homepage no longer loads or moved, and names minor homepage rows", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      ...PAGE,
      items: [
        {
          ...PAGE.items[0],
          field: "homepage",
          chosen: ["openalex"],
          values: {
            issn: "http://www.elsevier.com/locate/x",
            openalex: "https://www.sciencedirect.com/journal/x",
            jufo: "http://old.example.org/",
          },
          dissent: ["issn", "jufo"],
          links: {
            issn: {
              state: "moved",
              moved_to: "sciencedirect.com",
              status: null,
              checked_at: "2026-12-20T00:00:00Z",
            },
            jufo: {
              state: "dead",
              status: 404,
              moved_to: null,
              checked_at: "2026-12-20T00:00:00Z",
            },
          },
        },
        {
          ...PAGE.items[0],
          issn_l: "2345-6781",
          field: "homepage",
          level: "minor",
          values: {
            doaj: "https://journals.example.org/x",
            openalex: "https://example.org/x",
          },
        },
      ],
    });
    renderPage();
    expect(await screen.findByText("redirects to sciencedirect.com")).toBeInTheDocument();
    expect(screen.getByText("does not load (HTTP 404)")).toBeInTheDocument();
    expect(screen.getAllByText("(error)")).toHaveLength(2);
    expect(screen.getByText("Same site")).toBeInTheDocument();
    expect(screen.getByText("(differs from the value OJB uses)")).toBeInTheDocument();
  });

  it("offers no report when no homepage on the row loads", async () => {
    const dead = {
      state: "dead",
      status: 404,
      moved_to: null,
      checked_at: "2026-12-20T00:00:00Z",
    };
    vi.mocked(apiGet).mockResolvedValue({
      ...PAGE,
      items: [
        {
          ...PAGE.items[0],
          field: "homepage",
          chosen: ["openalex"],
          values: {
            openalex: "http://old.example.org/a",
            jufo: "http://old.example.org/b",
          },
          dissent: ["jufo"],
          fix_at: { jufo: { url: "https://jufo.example/report" } },
          links: { openalex: dead, jufo: dead },
        },
      ],
    });
    renderPage();
    expect(await screen.findByText("No source gives a homepage that loads.")).toBeInTheDocument();
    expect(screen.queryByText("(error)")).not.toBeInTheDocument();
    expect(screen.queryByText("Copy report text")).not.toBeInTheDocument();
    expect(screen.queryByText("Report to JUFO")).not.toBeInTheDocument();
  });

  it("labels the APC listing field, formats price lists, and counts hidden price rows", async () => {
    vi.mocked(apiGet).mockResolvedValue({
      ...PAGE,
      items: [
        {
          ...PAGE.items[0],
          field: "has_apc.apc_prices",
          values: { doaj: false, openalex: [{ value: 1650, currency: "EUR" }] },
        },
      ],
      groups: [
        {
          source: "openalex",
          field: "has_apc.apc_prices",
          level: "conflict",
          count: 1,
        },
      ],
      summary: {
        ...PAGE.summary,
        rows_total: 5,
        confirmed: 5,
        mismatched: 0,
        payload_missing: 0,
      },
    });

    renderPage();

    expect(await screen.findByText("Charges an APC")).toBeInTheDocument();
    expect(screen.getByText("1,650 EUR")).toBeInTheDocument();
    expect(
      screen.getByText(
        "The re-check confirmed 5 of 5 listed disagreements. The list shows 1 conflicts. It hides 4 small differences, such as another spelling of a name or a price in another currency.",
      ),
    ).toBeInTheDocument();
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
    expect(rules["/:inst/discrepancies"]["X-Robots-Tag"]).toBe("noindex, nofollow");
    // One source covers every institution's copy of the report (/ut, /rug, …);
    // the dumps rules keep their own sources.
    expect(Object.keys(rules)).toContain("/dumps/:path*");
    expect(rules["/dumps/:path*"]["X-Robots-Tag"]).toBe("noindex, nofollow");
  });
});
