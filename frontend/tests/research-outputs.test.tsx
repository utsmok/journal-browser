import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import { afterEach, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import { ResearchOutputsSection } from "@/components/research-outputs";
import type { components } from "@/lib/api-types";
import authors from "@/messages/en/authors.json";
import common from "@/messages/en/common.json";

// The source note reads the live limitations; the link under test doesn't.
vi.mock("@/hooks/use-api", () => ({ useLimitations: () => ({ data: [] }) }));

type ResearchOutput = components["schemas"]["AuthorResearchOutput"];

function output(overrides: Partial<ResearchOutput> = {}): ResearchOutput {
  return {
    doi: "10.5066/f7h70db4",
    title: "An open repository of ground-failure inventories",
    item_type: "dataset",
    source: "scholix",
    publisher: "U.S. Geological Survey",
    publication_year: 2017,
    landing_url: null,
    works: [],
    ...overrides,
  };
}

function renderExpanded(outputs: ResearchOutput[]) {
  const view = render(
    <NextIntlClientProvider locale="en" messages={{ common, authors }}>
      <ResearchOutputsSection outputs={outputs} />
    </NextIntlClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: /datasets and software/i, expanded: false }));
  return view;
}

afterEach(cleanup);

it("links a record without a landing page to its DOI", () => {
  renderExpanded([output()]);
  const title = screen.getByRole("link", {
    name: "An open repository of ground-failure inventories",
  });
  expect(title).toHaveAttribute("href", "https://doi.org/10.5066/f7h70db4");
});

it("keeps the landing page as the title link when the record has one", () => {
  renderExpanded([output({ landing_url: "https://zenodo.org/records/23468195" })]);
  const title = screen.getByRole("link", {
    name: "An open repository of ground-failure inventories",
  });
  expect(title).toHaveAttribute("href", "https://zenodo.org/records/23468195");
});
