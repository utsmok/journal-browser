import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import adminMessages from "@/messages/en/admin.json";
import citedMessages from "@/messages/en/cited.json";
import collabMessages from "@/messages/en/collaborations.json";
import commonMessages from "@/messages/en/common.json";
import docsMessages from "@/messages/en/docs.json";
import mapperMessages from "@/messages/en/mapper.json";

vi.mock("next/navigation", () => ({
  usePathname: () => "/ut/search",
  useParams: () => ({ inst: "ut", slug: "overview" }),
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

vi.mock("@/components/mapper/workspace/project-context", () => ({
  useProject: () => ({
    project: { id: "proj-1", name: "Test project" },
  }),
}));

const messages = {
  admin: adminMessages,
  cited: citedMessages,
  collaborations: collabMessages,
  common: commonMessages,
  docs: docsMessages,
  mapper: mapperMessages,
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

describe("Facet sidebars use labeled FacetSearchInput", () => {
  it("labels the facet search input in FilterPanel (FacetGroupList)", async () => {
    const { FacetGroupList } = await import("@/components/filter-panel");
    const values = Array.from({ length: 12 }, (_, i) => ({
      value: `pub-${i}`,
      label: `Publisher ${i}`,
      count: 10 - i,
    }));
    renderWithProviders(
      <FacetGroupList
        groups={[
          {
            key: "publisher",
            label: "Publisher",
            defaultOpen: true,
            searchable: true,
            activeValues: [],
            values,
          },
        ]}
        onToggle={vi.fn()}
      />,
    );
    const input = screen.getByLabelText("Filter publisher");
    expect(input).toHaveAttribute("type", "search");
  });

  it("labels the facet search input in CitedFilters", async () => {
    const { CitedFilters } = await import("@/components/cited/filters");
    const pub = Array.from({ length: 12 }, (_, i) => ({
      value: `P${i}`,
      label: `Publisher ${i}`,
      count: 50 - i,
    }));
    renderWithProviders(
      <CitedFilters
        facets={
          {
            pub,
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
            deal: [],
            read: [],
          } as never
        }
        params={{ filters: {} } as never}
        completeMax={2025}
        onChange={vi.fn()}
      />,
    );
    const input = screen.getByLabelText("Search publisher");
    expect(input).toHaveAttribute("type", "search");
  });

  it("labels the facet search input in CollaborationFacets", async () => {
    const { CollaborationFacets } = await import("@/components/collaborations/facets");
    const country = Array.from({ length: 12 }, (_, i) => ({
      value: `C${i}`,
      label: `Country ${i}`,
      count: 20 - i,
    }));
    renderWithProviders(
      <CollaborationFacets
        facets={
          {
            org_type: [],
            country,
            oa_status: [],
            topic: [],
            funder: [],
            project: [],
            source: [],
            orgunit: [],
          } as never
        }
        params={{}}
        onChange={vi.fn()}
        variant="rows"
      />,
    );
    const input = screen.getByLabelText("Filter country");
    expect(input).toHaveAttribute("type", "search");
  });
});

describe("FeedbackWidget accessibility", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  it("associates visible labels with title, category, and description and announces success via role=status", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(JSON.stringify({ id: 1 }), { status: 201 }),
    );
    const { FeedbackWidget } = await import("@/components/feedback/feedback-widget");
    renderWithProviders(<FeedbackWidget />);

    fireEvent.click(screen.getByRole("button", { name: "Report an issue" }));

    const statusRegion = screen.getByRole("status");
    expect(statusRegion).toHaveAttribute("aria-live", "polite");
    expect(statusRegion).toBeEmptyDOMElement();

    const titleInput = screen.getByLabelText("Title");
    const categorySelect = screen.getByLabelText("Category");
    const descriptionArea = screen.getByLabelText("Description");

    fireEvent.change(titleInput, { target: { value: "Broken link" } });
    fireEvent.change(categorySelect, { target: { value: "bug" } });
    fireEvent.change(descriptionArea, { target: { value: "Link returns 404." } });

    fireEvent.click(screen.getByRole("button", { name: "Send report" }));

    await waitFor(() => {
      // The same node as before the submit, or it would not be announced.
      expect(statusRegion).toHaveTextContent(commonMessages.feedback.success);
    });
  });

  it("announces submission error via role=alert without moving focus", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response("error", { status: 500 }));
    const { FeedbackWidget } = await import("@/components/feedback/feedback-widget");
    renderWithProviders(<FeedbackWidget />);

    fireEvent.click(screen.getByRole("button", { name: "Report an issue" }));

    const alertRegion = screen.getByRole("alert");
    expect(alertRegion).toBeEmptyDOMElement();

    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Broken link" } });
    fireEvent.change(screen.getByLabelText("Description"), {
      target: { value: "Link returns 404." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send report" }));

    await waitFor(() => {
      expect(alertRegion).toHaveTextContent(commonMessages.feedback.error);
    });
  });
});

describe("Admin, docs, and mapper form controls have explicit labels", () => {
  it("labels resolution notes in FeedbackSection", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify([
            {
              id: 7,
              created_at: "2026-01-01T10:00:00Z",
              title: "Typo on page",
              description: "Details here",
              category: "bug",
              status: "todo",
              priority: "normal",
              resolution_notes: "",
              page_url: "/ut/search",
            },
          ]),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );
    const { FeedbackSection } = await import("@/components/admin/feedback-table");
    renderWithProviders(<FeedbackSection token="tok" onUnauthorized={vi.fn()} />);

    const rowTitle = await screen.findByText("Typo on page");
    fireEvent.click(rowTitle);

    const notes = screen.getByLabelText("Resolution notes");
    expect(notes.tagName).toBe("TEXTAREA");
  });

  it("labels decision note in AuthorIdentityDrawer", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response(JSON.stringify({}), { status: 404 })),
    );
    const { AuthorIdentityDrawer } = await import("@/components/admin/author-identity-drawer");
    renderWithProviders(
      <AuthorIdentityDrawer
        token="tok"
        onClose={vi.fn()}
        onFlip={vi.fn()}
        busy={null}
        row={
          {
            source: "openaire",
            external_id: "ext-1",
            pure_uuid: "uuid-1",
            author_name: "Ada Lovelace",
            institution_id: 1,
            institution_code: "ut",
            status: "candidate",
            method: "name",
            confidence: 0.9,
            evidence: {},
            updated_at: "2026-01-01T00:00:00Z",
          } as never
        }
      />,
    );

    const noteInput = screen.getByLabelText("Note");
    expect(noteInput.tagName).toBe("INPUT");
  });

  it("labels decision note in WorkIdentityDrawer", async () => {
    const { WorkIdentityDrawer } = await import("@/components/admin/work-identity-drawer");
    renderWithProviders(
      <WorkIdentityDrawer
        onClose={vi.fn()}
        onFlip={vi.fn()}
        busy={null}
        row={
          {
            source: "openalex",
            source_pk: "doi:10.1234/abc",
            work_id: "w-1",
            work_title: "Sample work",
            institution_id: 1,
            institution_code: "ut",
            status: "candidate",
            matched_by: "doi",
            confidence: 1,
            note: null,
            updated_at: "2026-01-01T00:00:00Z",
          } as never
        }
      />,
    );

    const noteInput = screen.getByLabelText("Note");
    expect(noteInput.tagName).toBe("INPUT");
  });

  it("labels markdown editor and announces save errors in docs page-client", async () => {
    sessionStorage.setItem("jb-admin-token", "tok");
    const fetchMock = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (init?.method === "PUT") {
        return Promise.resolve(new Response("boom", { status: 500 }));
      }
      if (String(url).includes("/docs/overview")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              slug: "overview",
              title: "Overview",
              group: "Guide",
              order: 1,
              edited_count: 0,
              blocks: [
                { key: "p-0", type: "paragraph", text: "Editable paragraph", edited: false },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify([]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const { default: DocPage } = await import("@/app/(site)/[inst]/docs/[slug]/page-client");
    renderWithProviders(<DocPage />);

    const editBtn = await screen.findByRole("button", { name: "Editing: off" });
    fireEvent.click(editBtn);

    const paragraph = await screen.findByText("Editable paragraph");
    fireEvent.doubleClick(paragraph);

    const editor = screen.getByLabelText("Markdown content");
    expect(editor.tagName).toBe("TEXTAREA");
    fireEvent.change(editor, { target: { value: "Updated paragraph" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).not.toBeEmptyDOMElement();
    });
    sessionStorage.removeItem("jb-admin-token");
  });

  it("labels exclusion reason note input in mapper ScreenStage", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            items: [
              {
                work_id: 1,
                title: "Freshwater microplastics",
                abstract: "Sample abstract",
                year: 2025,
                state: "candidate",
                screening_label: null,
                authors: [],
                venue: "Water Research",
                doi: "10.1000/test",
                matched_terms: [],
                cites_core: 0,
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      ),
    );

    const { default: ScreenStage } = await import("@/components/mapper/stages/screen/index");
    renderWithProviders(<ScreenStage />);

    const reasonSelect = await screen.findByLabelText("Exclusion reason");
    fireEvent.change(reasonSelect, { target: { value: "reasonOther" } });

    const noteInput = screen.getByLabelText("Other exclusion reason");
    expect(noteInput.tagName).toBe("INPUT");
  });
});
