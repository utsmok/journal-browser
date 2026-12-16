/**
 * The SVG results views (clusters, timeline, overview) render the
 * visible rows and turn clicks and drags into focus and filters. The
 * view context and translations are mocked; the sigma network needs a
 * real canvas and is not covered here.
 */
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({
  focus: vi.fn(),
  setFilters: vi.fn(),
  contextValue: {} as Record<string, unknown>,
}));

h.contextValue = {
  data: {
    results: [],
    clusters: [
      {
        id: 0,
        label: "Citation analysis",
        terms: ["citations"],
        size: 3,
        seeds: 1,
        kept: 1,
        mean_score: 2,
      },
      {
        id: 1,
        label: "Peer review",
        terms: ["review"],
        size: 2,
        seeds: 0,
        kept: 0,
        mean_score: 1.5,
      },
    ],
    edges: [],
  },
  visible: [],
  checked: new Set<number>(),
  focus: h.focus,
  setFilters: h.setFilters,
  filters: { clusters: [], yearFrom: null, yearTo: null, venues: [], text: "", methods: [] },
};

vi.mock("@/lib/mapper/results", () => ({ useResultsView: () => h.contextValue }));
import mapperViews from "@/messages/en/mapperViews.json";
vi.mock("next-intl", () => ({
  useTranslations: () => (key: string, values?: Record<string, unknown>) => {
    const resolved = key
      .split(".")
      .reduce<unknown>((acc, part) => (acc as Record<string, unknown>)?.[part], mapperViews);
    const text = typeof resolved === "string" ? resolved : key;
    return text.replace(/\{(\w+)\}/g, (_match: string, name: string) =>
      String(values?.[name] ?? `{${name}}`),
    );
  },
}));

import ClustersView from "@/components/mapper/results/views/clusters";
import OverviewView from "@/components/mapper/results/views/overview";
import TimelineView from "@/components/mapper/results/views/timeline";

type Row = Record<string, unknown>;

const row = (over: Row): Row => ({
  work_id: 1,
  state: "candidate",
  rank: 1,
  score: 2,
  title: "A paper",
  authors: ["Jane Smith"],
  year: 2021,
  type: "article",
  venue: "Journal A",
  doi: null,
  openalex_id: null,
  cited_by_count: 10,
  is_retracted: false,
  has_abstract: true,
  topic: "AI",
  methods: ["keyword"],
  reasons: [],
  cluster: 0,
  x: 0.25,
  y: 0.75,
  new: false,
  ...over,
});

const setVisible = (rows: Row[]) => {
  h.contextValue.visible = rows;
};

describe("ClustersView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    h.contextValue.checked = new Set<number>([1]);
    setVisible([row({ work_id: 1 }), row({ work_id: 2, x: null, y: null, cluster: null })]);
  });

  it("draws placed papers, checked rings and the unplaced count", () => {
    const { container } = render(<ClustersView />);
    // One ring per checked row plus its dot.
    const svg = container.querySelector("svg");
    expect(svg).toBeTruthy();
    expect(svg?.getAttribute("aria-label")).toContain("1");
    expect(container.querySelector("circle")).toBeTruthy();
    expect(container.textContent).toContain("Not yet placed: 1");
    expect(container.textContent).toContain("Citation analysis");
  });

  it("focuses a paper on click and toggles a cluster on legend click", () => {
    const { container } = render(<ClustersView />);
    fireEvent.click(container.querySelector("g")!);
    expect(h.focus).toHaveBeenCalledWith(1);
    fireEvent.click(screen.getByText("Peer review").closest("button")!);
    expect(h.setFilters).toHaveBeenCalledWith({ clusters: [1] });
  });

  it("shows the empty state without visible rows", () => {
    setVisible([]);
    const { container } = render(<ClustersView />);
    expect(container.textContent).toContain("No results yet.");
  });
});

describe("TimelineView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    h.contextValue.checked = new Set<number>();
    setVisible([row({ work_id: 1, year: 2000 }), row({ work_id: 2, year: 2010, score: 5 })]);
  });

  const mockRects = (container: HTMLElement) => {
    const svg = container.querySelector("svg")!;
    svg.getBoundingClientRect = () => ({ left: 0, top: 0, width: 640, height: 280 }) as DOMRect;
    return svg;
  };

  it("draws one dot per paper with a year", () => {
    const { container } = render(<TimelineView />);
    expect(mockRects(container).querySelectorAll("circle")).toHaveLength(2);
    expect(container.querySelector("g title")?.textContent).toContain("A paper");
  });

  it("commits a drag as a year range filter", () => {
    const { container } = render(<TimelineView />);
    const target = mockRects(container).querySelector("rect")!;
    fireEvent.pointerDown(target, { pointerId: 1, clientX: 100 });
    fireEvent.pointerMove(target, { pointerId: 1, clientX: 200 });
    fireEvent.pointerUp(target, { pointerId: 1, clientX: 200 });
    expect(h.setFilters).toHaveBeenCalledWith({ yearFrom: 2001, yearTo: 2003 });
  });

  it("narrows to one year on a plain click", () => {
    const { container } = render(<TimelineView />);
    const target = mockRects(container).querySelector("rect")!;
    fireEvent.pointerDown(target, { pointerId: 1, clientX: 334 });
    fireEvent.pointerUp(target, { pointerId: 1, clientX: 334 });
    const call = h.setFilters.mock.calls[0][0] as { yearFrom: number; yearTo: number };
    expect(call.yearFrom).toBe(call.yearTo);
  });

  it("focuses a paper on dot click", () => {
    const { container } = render(<TimelineView />);
    fireEvent.click(container.querySelector("circle")!);
    expect(h.focus).toHaveBeenCalledWith(1);
  });
});

describe("OverviewView", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    h.contextValue.checked = new Set<number>();
    setVisible([
      row({ work_id: 1, year: 2020, venue: "Journal A" }),
      row({ work_id: 2, year: 2021, venue: "Journal B", methods: ["semantic"] }),
    ]);
  });

  it("renders a bar button per year and filters on click", () => {
    const { container } = render(<OverviewView />);
    expect(container.textContent).toContain("Journal A");
    fireEvent.click(screen.getByText("2020").closest("button")!);
    expect(h.setFilters).toHaveBeenCalledWith({ yearFrom: 2020, yearTo: 2020 });
  });

  it("filters by venue, topic text and method", () => {
    render(<OverviewView />);
    fireEvent.click(screen.getByText("Journal B").closest("button")!);
    expect(h.setFilters).toHaveBeenCalledWith({ venues: ["Journal B"] });
    fireEvent.click(screen.getByText("AI").closest("button")!);
    expect(h.setFilters).toHaveBeenCalledWith({ text: "AI" });
    fireEvent.click(screen.getByText("Meaning search").closest("button")!);
    expect(h.setFilters).toHaveBeenCalledWith({ methods: ["semantic"] });
  });

  it("lists topic groups from the result set", () => {
    render(<OverviewView />);
    fireEvent.click(screen.getByText("Peer review").closest("button")!);
    expect(h.setFilters).toHaveBeenCalledWith({ clusters: [1] });
  });
});

afterEach(cleanup);
