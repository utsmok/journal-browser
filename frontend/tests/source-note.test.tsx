import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { SourceNote } from "@/components/source-note";
import common from "@/messages/en/common.json";

const MOCK_LIMITATIONS = [
  {
    code: "stats-window",
    scope: "works",
    hint: "Counts cover the selected publication years only.",
    severity: "info",
    url: "https://example.org/docs/stats-window",
  },
  {
    code: "corpus-cutoff",
    scope: "journals",
    hint: "Includes journals active in the current harvest snapshot.",
    severity: "warning",
    url: "https://example.org/docs/corpus-cutoff",
  },
  {
    code: "pure-canon-primary",
    scope: "publications",
    hint: "Uses the institutional Pure repository as primary source.",
    severity: "info",
    url: "https://example.org/docs/pure-canon-primary",
  },
];

vi.mock("@/hooks/use-api", () => ({
  useLimitations: () => ({ data: MOCK_LIMITATIONS }),
}));

function renderInProvider(ui: ReactElement) {
  return render(
    <NextIntlClientProvider locale="en" messages={{ common }}>
      {ui}
    </NextIntlClientProvider>,
  );
}

afterEach(() => {
  cleanup();
});

describe("SourceNote", () => {
  it("renders a single caveat in semantic ul/li/p markup with an accessible link name", () => {
    renderInProvider(<SourceNote source="OpenAlex" codes={["stats-window"]} />);

    fireEvent.click(screen.getByRole("button", { name: "More about OpenAlex" }));

    const region = screen.getByRole("region", { name: "OpenAlex" });
    const list = within(region).getByRole("list");
    expect(list.tagName).toBe("UL");

    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(1);

    const paragraph = items[0].querySelector("p");
    expect(paragraph).not.toBeNull();
    expect(paragraph).toHaveTextContent(
      "Counts cover the selected publication years only. (works)",
    );

    const link = within(items[0]).getByRole("link", {
      name: "More info about stats-window",
    });
    expect(link).toHaveAttribute("href", "https://example.org/docs/stats-window");
    expect(link).toHaveTextContent("More info");
  });

  it("gives distinct accessible names to each More info link in multi-caveat popovers", () => {
    renderInProvider(
      <SourceNote
        source="Data provenance"
        codes={["stats-window", "corpus-cutoff", "pure-canon-primary"]}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "More about Data provenance" }));

    const region = screen.getByRole("region", { name: "Data provenance" });
    const list = within(region).getByRole("list");
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(3);

    for (const limitation of MOCK_LIMITATIONS) {
      const link = within(region).getByRole("link", {
        name: `More info about ${limitation.code}`,
      });
      expect(link).toHaveAttribute("href", limitation.url);
      expect(link).toHaveTextContent("More info");
    }

    for (const item of items) {
      expect(item.querySelector("p")).not.toBeNull();
    }
  });

  it("does not render an empty ul when caveats is empty", () => {
    renderInProvider(
      <SourceNote
        source="OpenAlex"
        howBuilt="Built from weekly OpenAlex snapshots."
        codes={["non-existent-code"]}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: "More about OpenAlex" }));

    const region = screen.getByRole("region", { name: "OpenAlex" });
    expect(region).toHaveTextContent("Built from weekly OpenAlex snapshots.");
    expect(within(region).queryByRole("list")).not.toBeInTheDocument();
  });
});
