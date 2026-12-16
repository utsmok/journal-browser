/**
 * The results pane parts (status line, toolbar, list, table, bulk bar)
 * render the visible rows and turn interactions into context calls and
 * result actions. The context, actions, project and translations are
 * mocked; the views/ components have their own file.
 */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  focus: vi.fn(),
  toggleChecked: vi.fn(),
  setFilters: vi.fn(),
  setSort: vi.fn(),
  setStateMutate: vi.fn(),
  expandMutate: vi.fn(),
  patchTree: vi.fn(),
  contextValue: {} as Record<string, unknown>,
}));

const makeRow = (n: number) => ({
  work_id: n,
  state: "candidate",
  rank: n,
  score: 100 - n,
  title: `Paper ${n}`,
  authors: ["Jane Smith"],
  year: 2021,
  type: "article",
  venue: "Journal A",
  doi: "10.1234/abc",
  openalex_id: `w${n}`,
  cited_by_count: 10,
  is_retracted: false,
  has_abstract: true,
  topic: null,
  methods: ["keyword"],
  via: [],
  signals: {
    keyword_rank: n,
    semantic_rank: null,
    cites_seeds: 1,
    cited_by_seeds: 0,
    cocitation: 0.5,
    coupling: 0.25,
    similarity: 0.8,
    cited_in_list: 2,
    excluded_share: 0,
  },
  reasons: [{ kind: "keyword_rank", value: n, of: null }],
  cluster: 0,
  x: null,
  y: null,
  new: n === 1,
});

const rows = [1, 2, 3].map(makeRow);

const fixtureData = {
  run: {
    status: "done",
    job_id: "j1",
    stage: null,
    started_at: null,
    finished_at: null,
    inputs_changed: false,
    usd: 0.01,
    methods: [
      { method: "keyword", enabled: true, found: 42, note: null as string | null },
      { method: "semantic", enabled: true, found: 17, note: null },
    ],
  },
  results: rows,
  clusters: [
    { id: 0, label: "Sleep studies", terms: ["sleep"], size: 3, seeds: 1, kept: 0, mean_score: 2 },
  ],
  edges: [],
  suggestions: {
    seeds: [2],
    terms: [{ term: "melatonin", count: 4, source: "seeds" }],
    missed_seeds: [],
    off_topic_clusters: [],
    saturation: { new_in_top50: 12, has_previous: true },
  },
  counts: { seeds: 1, kept: 0, excluded: 0, candidates: 3 },
};

h.contextValue = {
  data: fixtureData,
  visible: rows,
  byId: new Map(rows.map((r) => [r.work_id, r])),
  filters: {
    state: "open",
    methods: [],
    clusters: [],
    yearFrom: null,
    yearTo: null,
    types: [],
    venues: [],
    text: "",
    onlyNew: false,
  },
  setFilters: h.setFilters,
  resetFilters: vi.fn(),
  sort: "score",
  descending: true,
  setSort: h.setSort,
  view: "list",
  setView: vi.fn(),
  checked: new Set<number>([1, 2]),
  toggleChecked: h.toggleChecked,
  setChecked: vi.fn(),
  focused: null as number | null,
  focus: h.focus,
};

vi.mock("@/lib/mapper/results", () => ({
  useResultsView: () => h.contextValue,
  SEARCH_METHODS: ["keyword", "semantic", "references", "citing", "related", "recommended"],
  RESULT_VIEWS: ["list", "table", "network", "clusters", "timeline", "overview"],
  SORT_KEYS: [
    "score",
    "seed_links",
    "similarity",
    "keyword_rank",
    "semantic_rank",
    "cocitation",
    "coupling",
    "cited_in_list",
    "cited_by_count",
    "year",
  ],
  EMPTY_FILTERS: {
    state: "open",
    methods: [],
    clusters: [],
    yearFrom: null,
    yearTo: null,
    types: [],
    venues: [],
    text: "",
    onlyNew: false,
  },
  resultsKey: (projectId: string) => ["mapper", "project", projectId, "results"],
}));

vi.mock("@/lib/mapper/result-actions", () => ({
  useResultActions: () => ({
    run: { isPending: false },
    setState: { isPending: false, mutate: h.setStateMutate },
    expand: { isPending: false, mutate: h.expandMutate },
  }),
}));

vi.mock("@/lib/mapper/api", () => ({
  mapperPatch: h.patchTree,
}));

vi.mock("@/components/mapper/workspace/project-context", () => ({
  useProject: () => ({
    project: {
      id: "p1",
      query_tree: {
        concepts: [{ id: "b1", label: "Sleep", enabled: true, terms: [] }],
      },
    },
  }),
}));

import mapperResults from "@/messages/en/mapperResults.json";
vi.mock("next-intl", () => ({
  useTranslations: () => (key: string, values?: Record<string, unknown>) => {
    const resolved = key
      .split(".")
      .reduce<unknown>((acc, part) => (acc as Record<string, unknown>)?.[part], mapperResults);
    const text = typeof resolved === "string" ? resolved : key;
    return text
      .replace(
        /\{(\w+), plural, one \{([^}]*)\} other \{([^}]*)\}\}/g,
        (_m: string, name: string, one: string, other: string) => {
          const n = Number(values?.[name] ?? 0);
          return (n === 1 ? one : other).replace("#", String(n));
        },
      )
      .replace(/\{(\w+)\}/g, (_m: string, name: string) => String(values?.[name] ?? `{${name}}`));
  },
}));

import BulkBar from "@/components/mapper/results/bulk-bar";
import ListRows from "@/components/mapper/results/list";
import StatusLine from "@/components/mapper/results/status-line";
import SuggestionsStrip from "@/components/mapper/results/suggestions";
import TableRows from "@/components/mapper/results/table";
import Toolbar from "@/components/mapper/results/toolbar";

const client = new QueryClient();
const ui = (el: ReactElement) =>
  render(<QueryClientProvider client={client}>{el}</QueryClientProvider>);

beforeEach(() => {
  window.sessionStorage.clear();
  h.focus.mockClear();
  h.toggleChecked.mockClear();
  h.setFilters.mockClear();
  h.setSort.mockClear();
  h.setStateMutate.mockClear();
  h.expandMutate.mockClear();
  h.patchTree.mockClear();
  h.patchTree.mockResolvedValue({});
});

afterEach(cleanup);

describe("StatusLine", () => {
  it("shows the done summary with method chips, cost and saturation", () => {
    ui(<StatusLine />);
    expect(screen.getByText("3 papers from 2 methods")).toBeTruthy();
    expect(screen.getByText("Keyword search 42")).toBeTruthy();
    expect(screen.getByText("Cost of the last run: \$0.01")).toBeTruthy();
    expect(screen.getByText("12 of the top 50 are new since the last run.")).toBeTruthy();
  });

  it("filters by a method when its chip is clicked", () => {
    ui(<StatusLine />);
    fireEvent.click(screen.getByText("Meaning search 17"));
    expect(h.setFilters).toHaveBeenCalledWith({ methods: ["semantic"] });
  });

  it("marks a method chip with a note as muted with a hint", () => {
    fixtureData.run.methods[0].note = "Found nothing; the question words are too specific.";
    ui(<StatusLine />);
    const noted = screen.getByText("Keyword search 42");
    expect(noted.className).toContain("border-dashed");
    expect(noted.className).toContain("bg-[var(--muted)]");
    const plain = screen.getByText("Meaning search 17");
    expect(plain.className).not.toContain("border-dashed");
    fixtureData.run.methods[0].note = null;
  });

  it("shows the guide on a first idle run without results", () => {
    fixtureData.run.status = "idle";
    fixtureData.results = [];
    ui(<StatusLine />);
    expect(
      screen.getByText(
        "No results yet. Add your question, seed papers and search terms on the left, then run Update results.",
      ),
    ).toBeTruthy();
    fixtureData.run.status = "done";
    fixtureData.results = rows;
  });
});

describe("Toolbar", () => {
  it("renders the state tabs with counts and switches state", () => {
    ui(<Toolbar />);
    const keptTab = screen.getByRole("button", { name: /Kept/ });
    expect(within(keptTab).getByText("0")).toBeTruthy();
    fireEvent.click(keptTab);
    expect(h.setFilters).toHaveBeenCalledWith({ state: "kept" });
  });

  it("moves the sort through the select", () => {
    ui(<Toolbar />);
    fireEvent.change(screen.getByLabelText("Sort"), { target: { value: "year" } });
    expect(h.setSort).toHaveBeenCalledWith("year", true);
  });
});

describe("ListRows", () => {
  it("renders cards with reasons and moves the focus with j", () => {
    ui(<ListRows />);
    expect(screen.getByText("Paper 1")).toBeTruthy();
    expect(screen.getByText("Rank 2 in keyword search")).toBeTruthy();
    fireEvent.click(screen.getByText("Paper 1"));
    expect(h.focus).toHaveBeenCalledWith(1);
    // j with nothing focused focuses the first row.
    fireEvent.keyDown(window, { key: "j" });
    expect(h.focus).toHaveBeenCalledWith(1);
  });

  it("keeps the first card through its inline action", () => {
    ui(<ListRows />);
    fireEvent.click(screen.getAllByText("Keep")[0]);
    expect(h.setStateMutate).toHaveBeenCalledWith({ workIds: [1], state: "included" });
  });
});

describe("TableRows", () => {
  it("shows 50 rows at a time with the shared Show more pager", () => {
    const many = Array.from({ length: 60 }, (_, i) => makeRow(i + 1));
    fixtureData.results = many;
    h.contextValue.visible = many;
    h.contextValue.byId = new Map(many.map((r) => [r.work_id, r]));
    ui(<TableRows />);
    expect(screen.getByText("Paper 50")).toBeTruthy();
    expect(screen.queryByText("Paper 51")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show more" }));
    expect(screen.getByText("Paper 51")).toBeTruthy();
    expect(screen.getByText("Paper 60")).toBeTruthy();
    fixtureData.results = rows;
    h.contextValue.visible = rows;
    h.contextValue.byId = new Map(rows.map((r) => [r.work_id, r]));
  });
});

describe("Bulk actions through the list bar", () => {
  it("expands the checked rows", () => {
    ui(
      <div>
        <ListRows />
        <BulkBar />
      </div>,
    );
    fireEvent.click(screen.getByText("Add their references"));
    expect(h.expandMutate).toHaveBeenCalledWith({ workIds: [1, 2], direction: "references" });
    expect(screen.getByText("2 papers selected")).toBeTruthy();
  });
});

describe("SuggestionsStrip", () => {
  it("offers the suggested seed and adds a term to a topic", async () => {
    fixtureData.results = [];
    ui(<SuggestionsStrip />);
    expect(screen.getByText("Paper 2")).toBeTruthy();
    fireEvent.click(screen.getAllByText("Use as seed")[0]);
    expect(h.setStateMutate).toHaveBeenCalledWith({ workIds: [2], state: "core" });
    fireEvent.click(screen.getByText("Add to search terms"));
    fireEvent.click(screen.getByText("Sleep"));
    // The mutation runs the patched tree through react-query async.
    await waitFor(() => expect(h.patchTree).toHaveBeenCalled());
    fixtureData.results = rows;
  });

  it("collapses to the header line once a run has results", () => {
    ui(<SuggestionsStrip />);
    expect(screen.getByText(/Suggestions \(/)).toBeTruthy();
    expect(screen.queryByText("Paper 2")).toBeNull();
  });
});

describe("TableRows", () => {
  it("renders signal columns and sorts a signal column through the context", () => {
    ui(<TableRows />);
    expect(screen.getByText("Keyword rank")).toBeTruthy();
    expect(screen.getByText("Cited in these results")).toBeTruthy();
    fireEvent.click(screen.getByText("Score"));
    expect(h.setSort).toHaveBeenCalledWith("score", false);
  });

  it("focuses a row on click and exposes the Columns menu", () => {
    ui(<TableRows />);
    fireEvent.click(screen.getByText("Paper 3"));
    expect(h.focus).toHaveBeenCalledWith(3);
    fireEvent.click(screen.getByText("Columns"));
    expect(screen.getByText("Table columns")).toBeTruthy();
  });
});
