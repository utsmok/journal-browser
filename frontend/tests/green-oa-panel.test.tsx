import { NextIntlClientProvider } from "next-intl";
import { render, screen, cleanup } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { GreenOaPanel } from "@/components/journal/green-oa-panel";
import common from "@/messages/en/common.json";
import journals from "@/messages/en/journals.json";

vi.mock("@/hooks/use-api", () => ({ useLimitations: () => ({ data: [] }) }));

const zenodoFacts = {
  re3data_url: "https://www.re3data.org/repository/r3d100010468",
  certificates: ["CoreTrustSeal"],
  pid_systems: ["DOI"],
  licenses: ["CC0"],
};

function renderPanel(facts: Record<string, unknown>) {
  // One route naming a linked repository and one name nothing matched,
  // the two shapes the panel must tell apart.
  const greenOa = {
    in_opf: true,
    oa_prohibited: false,
    routes: {
      accepted: {
        locations: ["named_repository"],
        repositories: ["Zenodo", "Some Unknown Repo"],
        licenses: [],
        embargo_months: null,
        conditions: [],
        additional_oa_fee: "no",
      },
    },
    urls: [],
    repository_links: { Zenodo: "https://zenodo.org/" },
    repository_facts: facts,
    policy_uri: "https://example.org/policy",
  } as never;
  return render(
    <NextIntlClientProvider locale="en" messages={{ common, journals }}>
      <GreenOaPanel greenOa={greenOa} attribution={{}} />
    </NextIntlClientProvider>,
  );
}

afterEach(cleanup);

describe("GreenOaPanel re3data facts", () => {
  it("shows a certified repository's facts and re3data link next to its name", () => {
    renderPanel({ Zenodo: zenodoFacts });
    expect(screen.getByText("Zenodo").closest("a")).toHaveAttribute("href", "https://zenodo.org/");
    // One muted fragment holds the certificate, PID system, and licence
    // parts joined by middots, followed by the re3data record link.
    expect(screen.getByText(/CoreTrustSeal certified · DOI · CC0/)).toBeInTheDocument();
    expect(screen.getByText("re3data").closest("a")).toHaveAttribute(
      "href",
      "https://www.re3data.org/repository/r3d100010468",
    );
    // The unmatched repository stays plain: named in the sentence, never
    // linked, no facts fragment.
    const where = screen.getByText(/Where:/).closest("p");
    expect(where?.textContent).toContain("Some Unknown Repo");
    const hrefs = [...(where?.querySelectorAll("a") ?? [])].map((a) => a.getAttribute("href"));
    expect(hrefs).toEqual([
      "https://zenodo.org/",
      "https://www.re3data.org/repository/r3d100010468",
    ]);
  });

  it("keeps linked repositories without a re3data match plain", () => {
    renderPanel({});
    expect(screen.getByText("Zenodo").closest("a")).toHaveAttribute("href", "https://zenodo.org/");
    expect(screen.queryByText("CoreTrustSeal certified")).not.toBeInTheDocument();
    expect(screen.queryByText("re3data")).not.toBeInTheDocument();
  });
});
