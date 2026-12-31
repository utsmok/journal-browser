import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import * as React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import ScreenStage from "@/components/mapper/stages/screen";
import type { MapperProject } from "@/lib/mapper/api";
import * as api from "@/lib/mapper/api";
import * as screening from "@/lib/mapper/screening";
import type { ScreenItem } from "@/lib/mapper/screening";
import common from "@/messages/en/common.json";
import mapper from "@/messages/en/mapper.json";

const projectState: { current: MapperProject } = {
  current: {
    id: "proj-1",
    name: "Organ-on-chip review",
    brief: "Perfusion studies",
    institution_code: null,
    settings: {},
    vocabulary: {},
    query_tree: {},
    map_spec: {},
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  },
};

vi.mock("@/components/mapper/workspace/project-context", () => ({
  useProject: () => ({
    project: projectState.current,
    papers: [],
    tab: "screen" as const,
    setTab: vi.fn(),
  }),
}));

function makeItem(id: number, title: string, overrides: Partial<ScreenItem> = {}): ScreenItem {
  return {
    work_id: id,
    title,
    abstract: `Abstract about ${title}`,
    year: 2024,
    venue: "Journal of Tests",
    doi: `10.1000/test.${id}`,
    openalex_id: `W${id}`,
    state: "candidate",
    screening_label: null,
    note: null,
    cited_core: 0,
    ...overrides,
  };
}

function makeCorpus(): ScreenItem[] {
  return [
    makeItem(1, "Perfusion bioreactor core paper", { state: "core" }),
    makeItem(2, "Microfluidic organ-on-chip perfusion loop"),
    makeItem(3, "Quarterly bank earnings and stock volatility"),
    makeItem(4, "Liver organ-on-chip shear stress perfusion"),
  ];
}

function renderScreenStage(queryClient: QueryClient) {
  return render(
    <QueryClientProvider client={queryClient}>
      <NextIntlClientProvider locale="en" messages={{ common, mapper }}>
        <ScreenStage />
      </NextIntlClientProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  projectState.current = {
    ...projectState.current,
    id: "proj-1",
    name: "Organ-on-chip review",
  };
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("ScreenStage corpus memoization", () => {
  it("reuses the memoized TfidfCorpus across include, exclude, and undo mutations", async () => {
    const items = makeCorpus();
    vi.spyOn(api, "mapperGet").mockResolvedValue({ items });
    vi.spyOn(api, "mapperPost").mockResolvedValue({} as api.MapperPaper);
    const corpusSpy = vi.spyOn(screening, "TfidfCorpus");

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    renderScreenStage(queryClient);

    // Wait for initial queue to load and render the first candidate card.
    await waitFor(() => {
      expect(screen.getByText("0 of 3 labeled")).toBeInTheDocument();
    });

    // Initial render builds one empty corpus while pending, then one corpus
    // once items arrive.
    const callsAfterLoad = corpusSpy.mock.calls.length;
    expect(callsAfterLoad).toBeGreaterThanOrEqual(1);

    // Include the top card.
    fireEvent.click(screen.getByRole("button", { name: "Include" }));
    await waitFor(() => {
      expect(screen.getByText("1 of 3 labeled")).toBeInTheDocument();
    });
    expect(corpusSpy).toHaveBeenCalledTimes(callsAfterLoad);

    // Exclude the next card.
    fireEvent.click(screen.getByRole("button", { name: "Exclude" }));
    await waitFor(() => {
      expect(screen.getByText("2 of 3 labeled")).toBeInTheDocument();
    });
    expect(corpusSpy).toHaveBeenCalledTimes(callsAfterLoad);

    // Undo the last label.
    fireEvent.click(screen.getByRole("button", { name: "Undo last label" }));
    await waitFor(() => {
      expect(screen.getByText("1 of 3 labeled")).toBeInTheDocument();
    });
    expect(corpusSpy).toHaveBeenCalledTimes(callsAfterLoad);
  });

  it("reuses TfidfCorpus on unchanged markCore refetch and rebuilds when membership, text, or project changes", async () => {
    let serverItems = makeCorpus();
    vi.spyOn(api, "mapperGet").mockImplementation(async (path: string) => {
      if (path.includes("/projects/proj-2/")) {
        return {
          items: [
            makeItem(10, "Coastal erosion core study", { state: "core" }),
            makeItem(11, "Sediment transport measurements in estuaries"),
          ],
        };
      }
      return { items: serverItems.map((entry) => ({ ...entry })) };
    });
    vi.spyOn(api, "mapperPut").mockImplementation(async (path: string) => {
      const workId = Number(path.split("/").pop());
      serverItems = serverItems.map((entry) =>
        entry.work_id === workId ? { ...entry, state: "core" } : entry,
      );
      return {} as api.MapperPaper;
    });
    const corpusSpy = vi.spyOn(screening, "TfidfCorpus");

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const { rerender } = renderScreenStage(queryClient);

    await waitFor(() => {
      expect(screen.getByText("0 of 3 labeled")).toBeInTheDocument();
    });
    const callsAfterLoad = corpusSpy.mock.calls.length;

    // Press "c" to mark the shown paper core; server returns same work IDs and text
    // with only `state: "core"` changed, so TfidfCorpus is reused.
    fireEvent.keyDown(window, { key: "c" });
    await waitFor(() => {
      expect(screen.getByText("0 of 2 labeled")).toBeInTheDocument();
    });
    expect(corpusSpy).toHaveBeenCalledTimes(callsAfterLoad);

    // Now simulate a markCore refetch where corpus membership/text also changed
    // (a new candidate paper was added and an existing title was updated).
    serverItems = [
      ...serverItems.map((entry) =>
        entry.work_id === 3 ? { ...entry, title: "Updated banking earnings title" } : entry,
      ),
      makeItem(5, "New perfusion scaffold candidate paper"),
    ];
    fireEvent.keyDown(window, { key: "c" });
    await waitFor(() => {
      expect(screen.getByText("0 of 2 labeled")).toBeInTheDocument();
      expect(corpusSpy.mock.calls.length).toBe(callsAfterLoad + 1);
    });

    // Switching to another project loads a different corpus and builds a new TfidfCorpus.
    const callsBeforeProjectSwitch = corpusSpy.mock.calls.length;
    projectState.current = {
      ...projectState.current,
      id: "proj-2",
      name: "Coastal review",
    };
    rerender(
      <QueryClientProvider client={queryClient}>
        <NextIntlClientProvider locale="en" messages={{ common, mapper }}>
          <ScreenStage />
        </NextIntlClientProvider>
      </QueryClientProvider>,
    );
    await waitFor(() => {
      expect(screen.getByText("Sediment transport measurements in estuaries")).toBeInTheDocument();
    });
    expect(corpusSpy.mock.calls.length).toBeGreaterThan(callsBeforeProjectSwitch);
  });
});
