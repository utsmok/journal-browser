"use client";

/**
 * Shared state of the search workspace's Results tab
 * (docs/dev/lit-wizard/REVAMP.md): the ranked results query, and one
 * filter, sort and selection that every view (list, table, network,
 * clusters, timeline, overview) reads. Views never filter on their own;
 * they render `useResultsView().visible`.
 */
import { useQuery } from "@tanstack/react-query";
import * as React from "react";

import type { components } from "@/lib/api-types";
import { mapperGet } from "@/lib/mapper/api";

type Schemas = components["schemas"];

export type Results = Schemas["ResultsOut"];
export type ResultRow = Schemas["ResultRow"];
export type ResultReason = Schemas["ResultReason"];
export type ResultSignals = Schemas["ResultSignals"];
export type ResultCluster = Schemas["ResultCluster"];
export type ResultSuggestions = Schemas["ResultSuggestions"];
export type SearchRun = Schemas["SearchRunOut"];
export type SearchMethod = ResultRow["methods"][number];
export type SearchPrice = Schemas["SearchPriceOut"];
export type AutocompleteWork = Schemas["AutocompleteWork"];

export const SEARCH_METHODS: SearchMethod[] = [
  "keyword",
  "semantic",
  "references",
  "citing",
  "related",
  "recommended",
];

export const RESULT_VIEWS = [
  "list",
  "table",
  "network",
  "clusters",
  "timeline",
  "overview",
] as const;
export type ResultViewId = (typeof RESULT_VIEWS)[number];

/** Sort keys: the fused score or one signal (PUREsuggest/Inciteful
 * style flat lists). */
export const SORT_KEYS = [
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
] as const;
export type SortKey = (typeof SORT_KEYS)[number];

export type ResultStateFilter = "open" | "seeds" | "kept" | "excluded" | "all";

export type ResultFilters = {
  state: ResultStateFilter;
  methods: SearchMethod[];
  clusters: number[];
  yearFrom: number | null;
  yearTo: number | null;
  types: string[];
  venues: string[];
  text: string;
  onlyNew: boolean;
};

export const EMPTY_FILTERS: ResultFilters = {
  state: "open",
  methods: [],
  clusters: [],
  yearFrom: null,
  yearTo: null,
  types: [],
  venues: [],
  text: "",
  onlyNew: false,
};

export const resultsKey = (projectId: string) => ["mapper", "project", projectId, "results"];

/** The ranked results; polls every 2 s while a run is in flight so the
 * list fills in as methods finish. */
export function useResults(projectId: string) {
  return useQuery({
    queryKey: resultsKey(projectId),
    queryFn: ({ signal }) =>
      mapperGet<Results>(`/projects/${projectId}/results`, undefined, signal),
    refetchInterval: (query) => (query.state.data?.run.status === "running" ? 2000 : false),
  });
}

const STATE_MATCH: Record<ResultStateFilter, (state: ResultRow["state"]) => boolean> = {
  open: (state) => state === "candidate",
  seeds: (state) => state === "core",
  kept: (state) => state === "included",
  excluded: (state) => state === "excluded",
  all: () => true,
};

export function applyFilters(rows: ResultRow[], filters: ResultFilters): ResultRow[] {
  const text = filters.text.trim().toLowerCase();
  return rows.filter(
    (row) =>
      STATE_MATCH[filters.state](row.state) &&
      (filters.methods.length === 0 || filters.methods.some((m) => row.methods.includes(m))) &&
      (filters.clusters.length === 0 ||
        (row.cluster !== null && filters.clusters.includes(row.cluster))) &&
      (filters.yearFrom === null || (row.year !== null && row.year >= filters.yearFrom)) &&
      (filters.yearTo === null || (row.year !== null && row.year <= filters.yearTo)) &&
      (filters.types.length === 0 || (row.type !== null && filters.types.includes(row.type))) &&
      (filters.venues.length === 0 || (row.venue !== null && filters.venues.includes(row.venue))) &&
      (!filters.onlyNew || row.new) &&
      (!text ||
        row.title.toLowerCase().includes(text) ||
        row.authors.some((a) => a.toLowerCase().includes(text)) ||
        (row.venue ?? "").toLowerCase().includes(text)),
  );
}

/** Larger is better for every key; ranks invert so rank 1 sorts first,
 * and a missing signal always sorts last. */
export function sortValue(row: ResultRow, key: SortKey): number {
  const s = row.signals;
  switch (key) {
    case "score":
      return row.score;
    case "seed_links":
      return s.cites_seeds + s.cited_by_seeds;
    case "similarity":
      return s.similarity ?? Number.NEGATIVE_INFINITY;
    case "keyword_rank":
      return s.keyword_rank === null ? Number.NEGATIVE_INFINITY : -s.keyword_rank;
    case "semantic_rank":
      return s.semantic_rank === null ? Number.NEGATIVE_INFINITY : -s.semantic_rank;
    case "cocitation":
      return s.cocitation;
    case "coupling":
      return s.coupling;
    case "cited_in_list":
      return s.cited_in_list;
    case "cited_by_count":
      return row.cited_by_count;
    case "year":
      return row.year ?? Number.NEGATIVE_INFINITY;
  }
}

export function sortRows(rows: ResultRow[], key: SortKey, descending = true): ResultRow[] {
  const sign = descending ? -1 : 1;
  return [...rows].sort((a, b) => {
    const va = sortValue(a, key);
    const vb = sortValue(b, key);
    // A missing signal (-Infinity from sortValue) sorts last in both
    // directions, as the sortValue comment promises.
    if (va !== vb && (va === Number.NEGATIVE_INFINITY || vb === Number.NEGATIVE_INFINITY)) {
      return va === Number.NEGATIVE_INFINITY ? 1 : -1;
    }
    return sign * (va - vb) || a.rank - b.rank;
  });
}

type ResultsViewValue = {
  data: Results | undefined;
  /** Filtered and sorted rows every view renders. */
  visible: ResultRow[];
  byId: Map<number, ResultRow>;
  filters: ResultFilters;
  setFilters: (update: Partial<ResultFilters>) => void;
  resetFilters: () => void;
  sort: SortKey;
  descending: boolean;
  setSort: (key: SortKey, descending?: boolean) => void;
  view: ResultViewId;
  setView: (view: ResultViewId) => void;
  /** Checked rows for bulk actions. */
  checked: Set<number>;
  toggleChecked: (workId: number) => void;
  setChecked: (ids: number[]) => void;
  /** The row the details panel shows. */
  focused: number | null;
  focus: (workId: number | null) => void;
};

const ResultsViewContext = React.createContext<ResultsViewValue | null>(null);

export function useResultsView(): ResultsViewValue {
  const value = React.useContext(ResultsViewContext);
  if (!value) throw new Error("useResultsView outside of a ResultsViewProvider");
  return value;
}

const VIEW_STORAGE = "jb-mapper-results-view";

export function ResultsViewProvider({
  projectId,
  children,
}: {
  projectId: string;
  children: React.ReactNode;
}) {
  const { data } = useResults(projectId);
  const [filters, setFilterState] = React.useState<ResultFilters>(EMPTY_FILTERS);
  const [sort, setSortKey] = React.useState<SortKey>("score");
  const [descending, setDescending] = React.useState(true);
  const [view, setViewState] = React.useState<ResultViewId>("list");
  const [checked, setCheckedState] = React.useState<Set<number>>(new Set());
  const [focused, setFocused] = React.useState<number | null>(null);

  React.useEffect(() => {
    const stored = window.localStorage.getItem(VIEW_STORAGE);
    if (stored && (RESULT_VIEWS as readonly string[]).includes(stored)) {
      setViewState(stored as ResultViewId);
    }
  }, []);

  const value = React.useMemo<ResultsViewValue>(() => {
    const rows = data?.results ?? [];
    return {
      data,
      visible: sortRows(applyFilters(rows, filters), sort, descending),
      byId: new Map(rows.map((row) => [row.work_id, row])),
      filters,
      setFilters: (update) => setFilterState((prev) => ({ ...prev, ...update })),
      resetFilters: () => setFilterState(EMPTY_FILTERS),
      sort,
      descending,
      setSort: (key, desc = true) => {
        setSortKey(key);
        setDescending(desc);
      },
      view,
      setView: (next) => {
        setViewState(next);
        window.localStorage.setItem(VIEW_STORAGE, next);
      },
      checked,
      toggleChecked: (workId) =>
        setCheckedState((prev) => {
          const next = new Set(prev);
          if (next.has(workId)) next.delete(workId);
          else next.add(workId);
          return next;
        }),
      setChecked: (ids) => setCheckedState(new Set(ids)),
      focused,
      focus: setFocused,
    };
  }, [data, filters, sort, descending, view, checked, focused]);

  return <ResultsViewContext.Provider value={value}>{children}</ResultsViewContext.Provider>;
}
