"use client";

/**
 * Explore stage: run expansion rounds as jobs, judge the candidates in
 * a sortable table (scores from lib/mapper/scoring.ts), find bridging
 * paths with the connector, and see the network as a lazy sigma graph.
 * The table is the accessible alternative to the graph.
 */
import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { InfoTip } from "@/components/ui/hint";
import { SortHead } from "@/components/ui/sort-head";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useProject, useNextAction } from "@/components/mapper/workspace/project-context";
import { pickedGraphEdges, pickedGraphNodes } from "@/lib/mapper/explorer-graph";
import { ApiError, mapperGet, mapperPost, mapperPut } from "@/lib/mapper/api";
import {
  scoreCandidates,
  suggestStopping,
  explorerBoosts,
  type Scored,
  type SortKey,
} from "@/lib/mapper/scoring";
import { useJob } from "@/lib/mapper/use-job";
import { useShortcuts } from "@/lib/mapper/use-shortcuts";
import type { components } from "@/lib/api-types";

import type { GraphDatum } from "./graph";
import CandidateTimeline, { type TimelineDatum } from "./timeline";

type ExplorerOut = components["schemas"]["ExplorerOut"];
type ConnectorOut = components["schemas"]["ConnectorOut"];
type ExpandMode = components["schemas"]["ExploreIn"]["mode"];
type ExplorePrice = components["schemas"]["ExplorePriceOut"];
type ProjectState = components["schemas"]["PaperPut"]["state"];
type CitingStat = components["schemas"]["CitingStat"];

type SortField = SortKey | "title" | "year" | "round" | "foundational" | "recent";
type ViewMode = "table" | "timeline" | "graph";
type Candidate = Scored<components["schemas"]["CandidateOut"]>;

const MODES: { value: ExpandMode; label: string; hint: string }[] = [
  {
    value: "foundations",
    label: "Foundations",
    hint: "References of your selection: the older work it builds on.",
  },
  { value: "new", label: "New work", hint: "Papers that cite your selection." },
  {
    value: "similar",
    label: "Similar",
    hint: "Related works and near neighbours of your selection.",
  },
  {
    value: "recommendations",
    label: "Recommendations",
    hint: "Semantic Scholar recommendations, with excluded papers as negatives.",
  },
  {
    value: "query",
    label: "Query",
    hint: "Top results of your current query from the Query stage.",
  },
  {
    value: "all",
    label: "All",
    hint: "One round of every direction: references, citing works, related works, recommendations, and query results.",
  },
];

/** Work types offered to the explorer scope (OpenAlex `type` values). */
const WORK_TYPES = [
  "article",
  "review",
  "preprint",
  "book-chapter",
  "monograph",
  "conference-paper",
  "report",
  "dataset",
];

const SCORE_COLUMNS: {
  key: SortKey;
  label: string;
  hint: string;
  format: (candidate: Candidate) => string;
}[] = [
  {
    key: "linkCount",
    label: "Links",
    hint: "Cited by k of your papers plus cites k of them, doubled per boost keyword, less links that come from excluded papers.",
    format: (c) => c.scores.linkCount.toFixed(1),
  },
  {
    key: "cocitation",
    label: "Co-citation",
    hint: "Salton index: how often this paper and your selection are cited together.",
    format: (c) => c.scores.cocitation.toFixed(2),
  },
  {
    key: "coupling",
    label: "Coupling",
    hint: "Adamic/Adar over shared references, down-weighting references many papers share.",
    format: (c) => c.scores.coupling.toFixed(2),
  },
  {
    key: "similarity",
    label: "Similarity",
    hint: "Cosine similarity to your selection's text vector.",
    format: (c) => (c.scores.similarity == null ? "—" : c.scores.similarity.toFixed(2)),
  },
  {
    key: "combined",
    label: "Combined",
    hint: "Mean rank over the four scores; lower is better.",
    format: (c) => (c.scores.combined == null ? "—" : c.scores.combined.toFixed(2)),
  },
];

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError && err.status === 402
    ? "The server OpenAlex budget is used up for today; add your own key."
    : fallback;
}

export default function Stage() {
  const { project, select } = useProject();
  const projectId = project.id;
  const queryClient = useQueryClient();

  const exploreKey = React.useMemo(
    () => ["mapper", "project", projectId, "explore"] as const,
    [projectId],
  );
  const explore = useQuery({
    queryKey: exploreKey,
    queryFn: ({ signal }) =>
      mapperGet<ExplorerOut>(`/projects/${projectId}/explore`, undefined, signal),
  });

  const view = explore.data;
  const selection = React.useMemo(() => view?.selection ?? [], [view]);
  const rounds = view?.rounds ?? [];
  const nextRound = rounds.length > 0 ? Math.max(...rounds.map((r) => r.round)) + 1 : 1;
  const stopSuggested = suggestStopping(rounds);

  // Boost keywords for the link score: one per enabled query concept,
  // its terms joined as alternatives ("a|b" counts once).
  const boosts = React.useMemo(() => explorerBoosts(project.query_tree), [project.query_tree]);

  const scored = React.useMemo(() => {
    const currentYear = new Date().getFullYear();
    return scoreCandidates(view?.candidates ?? [], boosts, currentYear) as Candidate[];
  }, [view?.candidates, boosts]);

  const [sort, setSort] = React.useState<{ key: SortField; dir: "asc" | "desc" }>({
    key: "linkCount",
    dir: "desc",
  });
  const rows = React.useMemo(() => {
    const factor = sort.dir === "asc" ? 1 : -1;
    const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
    const value = (row: Candidate): string | number => {
      switch (sort.key) {
        case "title":
          return row.title;
        case "year":
          return row.year ?? 0;
        case "round":
          return row.round;
        case "linkCount":
          return row.scores.linkCount;
        case "cocitation":
          return row.scores.cocitation;
        case "coupling":
          return row.scores.coupling;
        case "similarity":
          return row.scores.similarity ?? -1;
        case "combined":
          return row.scores.combined ?? Number.POSITIVE_INFINITY;
        case "foundational":
        case "recent":
          // Cohort rank ascending; rows outside the band sort last.
          return row.scores.band === sort.key && row.scores.bandRank != null
            ? row.scores.bandRank
            : Number.POSITIVE_INFINITY;
      }
    };
    return [...scored].sort((a, b) => {
      const va = value(a);
      const vb = value(b);
      if (typeof va === "string" && typeof vb === "string") {
        return factor * collator.compare(va, vb);
      }
      return factor * (Number(va) - Number(vb));
    });
  }, [scored, sort]);

  const refreshViews = React.useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: exploreKey });
    void queryClient.invalidateQueries({ queryKey: ["mapper", "project", projectId, "papers"] });
  }, [exploreKey, projectId, queryClient]);

  const setState = useMutation({
    mutationFn: ({ workId, state }: { workId: number; state: ProjectState }) =>
      mapperPut(`/projects/${projectId}/papers/${workId}`, { state }),
    onSuccess: refreshViews,
  });

  // j/k highlight a row, c/i/x/u act on it; u restores the row's state
  // from before the last change, whatever set it.
  const [cursor, setCursor] = React.useState(0);
  const cursorRow = rows.length > 0 ? Math.min(cursor, rows.length - 1) : 0;
  const cursorRef = React.useRef<HTMLTableRowElement | null>(null);
  React.useEffect(() => {
    cursorRef.current?.scrollIntoView({ block: "nearest" });
  }, [cursorRow]);
  const lastChange = React.useRef<{ workId: number; from: ProjectState } | null>(null);
  const applyState = (row: Candidate, state: ProjectState) => {
    if (setState.isPending) return;
    lastChange.current = { workId: row.work_id, from: row.state };
    setState.mutate({ workId: row.work_id, state });
  };
  useShortcuts({
    onMove: (delta) => setCursor((index) => Math.max(Math.min(index + delta, rows.length - 1), 0)),
    onCore: () => {
      const row = rows[cursorRow];
      if (row) applyState(row, "core");
    },
    onInclude: () => {
      const row = rows[cursorRow];
      if (row) applyState(row, "included");
    },
    onExclude: () => {
      const row = rows[cursorRow];
      if (row) applyState(row, "excluded");
    },
    onUndo: () => {
      const last = lastChange.current;
      if (last && !setState.isPending) setState.mutate({ workId: last.workId, state: last.from });
    },
  });

  // Expansion round as a job; a finished round changes the candidates,
  // so the explore query refetches.
  const [mode, setMode] = React.useState<ExpandMode>("foundations");
  const [jobId, setJobId] = React.useState<string | null>(null);
  const [jobRound, setJobRound] = React.useState(1);
  const [startError, setStartError] = React.useState<string | null>(null);
  const job = useJob(projectId, jobId, {
    onDone: () => void queryClient.invalidateQueries({ queryKey: exploreKey }),
  });

  // Year-range and work-type scope applied before the graph is built
  // (DESIGN.md 321-323); sent with every round request.
  const [yearFrom, setYearFrom] = React.useState("");
  const [yearTo, setYearTo] = React.useState("");
  const [types, setTypes] = React.useState<string[]>([]);
  const scope = React.useMemo(
    () => ({
      year_from: yearFrom ? Number(yearFrom) : undefined,
      year_to: yearTo ? Number(yearTo) : undefined,
      types,
    }),
    [yearFrom, yearTo, types],
  );

  const startRound = async (body: { mode: ExpandMode; round: number; page?: number }) => {
    setStartError(null);
    try {
      const { job_id } = await mapperPost<{ job_id: string }>(`/projects/${projectId}/explore`, {
        ...body,
        ...scope,
      });
      setJobRound(body.round);
      setJobId(job_id);
    } catch (err) {
      setStartError(errorText(err, "The expansion could not start."));
    }
  };

  const startExpansion = () => void startRound({ mode, round: nextRound });

  // Load more citing works for one selection paper: the next page as a
  // new round (DESIGN.md 321-325). A full page holds 100 works.
  const loadMoreCiting = (stat: CitingStat) =>
    void startRound({ mode: "new", round: nextRound, page: Math.floor(stat.loaded / 100) + 1 });

  // Price preview before run, like the other paid modes. The bottom bar
  // shows the same numbers through useNextAction.
  const [price, setPrice] = React.useState<ExplorePrice | null>(null);
  const [priceBusy, setPriceBusy] = React.useState(false);
  const { publish } = useNextAction();
  React.useEffect(() => {
    if (price) {
      publish({ label: `Start round ${nextRound}`, usd: price.usd, calls: price.calls });
    } else {
      publish(null);
    }
    return () => publish(null);
  }, [price, publish, nextRound]);

  const estimate = async () => {
    setPriceBusy(true);
    try {
      const data = await mapperPost<ExplorePrice>(`/projects/${projectId}/explore/price`, {
        mode,
      });
      setPrice(data);
    } catch {
      setPrice(null);
    } finally {
      setPriceBusy(false);
    }
  };

  // Connector: shortest citation paths between two selection papers.
  const [fromId, setFromId] = React.useState("");
  const [toId, setToId] = React.useState("");
  const [paths, setPaths] = React.useState<ConnectorOut | null>(null);
  const [connBusy, setConnBusy] = React.useState(false);
  const titleById = React.useMemo(() => {
    const map = new Map<number, string>();
    for (const paper of selection) map.set(paper.work_id, paper.title);
    for (const row of view?.candidates ?? []) map.set(row.work_id, row.title);
    return map;
  }, [selection, view?.candidates]);

  const runConnector = async () => {
    if (!fromId || !toId) return;
    setConnBusy(true);
    setPaths(null);
    try {
      const data = await mapperPost<ConnectorOut>(`/projects/${projectId}/explore/connector`, {
        group_a: [Number(fromId)],
        group_b: [Number(toId)],
        max_paths: 5,
      });
      setPaths(data);
    } catch (err) {
      setStartError(errorText(err, "The connector could not run."));
    } finally {
      setConnBusy(false);
    }
  };

  // View mode: the ranked table is the default and the accessible
  // reference; timeline and graph are alternatives over the same rows.
  const [viewMode, setViewMode] = React.useState<ViewMode>("table");

  // Graph data, built only while the graph is shown.
  const graphData = React.useMemo(() => {
    if (!view) return { nodes: [] as GraphDatum[], edges: [] as [number, number][] };
    const picked = pickedGraphNodes(
      selection.map((p) => p.work_id),
      scored,
    );
    return {
      nodes: [
        ...selection.map((p) => ({
          work_id: p.work_id,
          title: p.title,
          state: p.state,
          linkCount: 0,
        })),
        ...scored
          .filter((row) => picked.has(row.work_id))
          .map((row) => ({
            work_id: row.work_id,
            title: row.title,
            state: row.state,
            linkCount: row.scores.linkCount,
          })),
      ],
      edges: pickedGraphEdges(view.edges, picked),
    };
  }, [view, scored, selection]);

  // Timeline rows (x = year, y = links score, color = band).
  const timelineRows = React.useMemo<TimelineDatum[]>(
    () =>
      scored.map((row) => ({
        work_id: row.work_id,
        title: row.title,
        year: row.year,
        score: row.scores.linkCount,
        band: row.scores.band,
      })),
    [scored],
  );

  const sortHead = (field: SortField, label: string, natural: "asc" | "desc", hint?: string) => {
    const active = sort.key === field;
    return (
      <TableHead
        aria-sort={active ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}
        className={field === "title" ? undefined : "text-right"}
      >
        <SortHead
          label={label}
          hint={hint}
          direction={active ? sort.dir : null}
          natural={natural}
          onClick={() =>
            setSort((prev) =>
              prev.key === field
                ? { key: field, dir: prev.dir === "asc" ? "desc" : "asc" }
                : { key: field, dir: natural },
            )
          }
        />
      </TableHead>
    );
  };

  if (explore.isPending) {
    return <p className="p-4 text-sm text-[var(--muted-foreground)]">…</p>;
  }
  if (explore.isError) {
    return (
      <p className="p-4 text-sm text-[var(--destructive)]">
        {explore.error instanceof ApiError && explore.error.status === 402
          ? "The server OpenAlex budget is used up for today; add your own key."
          : "The candidates could not be loaded."}
      </p>
    );
  }

  const progress = job.job?.progress ?? {};

  return (
    <div className="space-y-6 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold">Explore</h2>
        <span className="text-sm text-[var(--muted-foreground)]">
          {selection.length} selection papers, {scored.length} candidates.
          <InfoTip
            label="Keyboard shortcuts"
            content="j highlights the next row and k the previous one. i includes the highlighted row, x excludes it, c marks it core, u undoes the last change. Shortcuts do nothing while you type in a field."
            className="ml-1 align-middle"
          />
        </span>
        {stopSuggested && (
          <Badge variant="secondary">
            Suggests stopping
            <InfoTip
              label="Suggests stopping"
              content="The last round added no included papers (Wohlin's saturation signal). This reports saturation, not that every relevant paper has been found."
              className="ml-1 align-middle"
            />
          </Badge>
        )}
        <div className="ml-auto flex items-center gap-1" role="group" aria-label="Candidate view">
          {(["table", "timeline", "graph"] as const).map((option) => (
            <Button
              key={option}
              variant={viewMode === option ? "default" : "outline"}
              size="sm"
              aria-pressed={viewMode === option}
              onClick={() => setViewMode(option)}
              disabled={rows.length === 0 && option !== "table"}
            >
              {option === "table" ? "Table" : option === "timeline" ? "Timeline" : "Graph"}
            </Button>
          ))}
        </div>
      </div>

      {selection.length === 0 && (
        <p className="text-sm text-[var(--muted-foreground)]">
          No core papers yet. Add seeds in the first stage; the explorer ranks candidates by their
          links to them.
        </p>
      )}

      {startError && (
        <p role="alert" className="text-sm text-[var(--destructive)]">
          {startError}
        </p>
      )}

      <section aria-labelledby="explore-run-heading">
        <h2 id="explore-run-heading" className="text-sm font-semibold">
          Run a round
        </h2>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          Round {nextRound} expands one level from your selection and ranks the new candidates from
          stored data. Re-running a finished round costs nothing.
        </p>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <label htmlFor="explore-mode" className="text-sm font-medium">
            Direction
          </label>
          <select
            id="explore-mode"
            value={mode}
            onChange={(e) => {
              setMode(e.target.value as ExpandMode);
              setPrice(null); // the old estimate was for another mode
            }}
            className="rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1.5 text-sm"
          >
            {MODES.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </select>
          <InfoTip
            label={MODES.find((m) => m.value === mode)?.label ?? "Direction"}
            content={MODES.find((m) => m.value === mode)?.hint ?? ""}
          />
          <label htmlFor="explore-year-from" className="text-sm font-medium">
            From year
          </label>
          <input
            id="explore-year-from"
            type="number"
            inputMode="numeric"
            value={yearFrom}
            onChange={(e) => setYearFrom(e.target.value)}
            placeholder="e.g. 2015"
            className="w-24 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1.5 text-sm"
          />
          <label htmlFor="explore-year-to" className="text-sm font-medium">
            To year
          </label>
          <input
            id="explore-year-to"
            type="number"
            inputMode="numeric"
            value={yearTo}
            onChange={(e) => setYearTo(e.target.value)}
            placeholder="e.g. 2026"
            className="w-24 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1.5 text-sm"
          />
          <label htmlFor="explore-types" className="text-sm font-medium">
            Types
          </label>
          <select
            id="explore-types"
            multiple
            size={3}
            value={types}
            onChange={(e) =>
              setTypes(Array.from(e.target.selectedOptions, (option) => option.value))
            }
            className="rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1.5 text-sm"
          >
            {WORK_TYPES.map((type) => (
              <option key={type} value={type}>
                {type}
              </option>
            ))}
          </select>
          <InfoTip
            label="Scope"
            content="Year range and work types are applied before the round builds the network: the citing and query searches filter server-side, stored reference and related lists filter locally."
          />
          <Button variant="outline" size="sm" disabled={priceBusy} onClick={() => void estimate()}>
            Estimate cost
          </Button>
          {price && (
            <span className="text-[var(--muted-foreground)]">
              ${price.usd.toFixed(4)} (
              {Object.entries(price.calls)
                .map(([cls, n]) => `${n} ${cls}`)
                .join(", ")}
              )
            </span>
          )}
          <Button
            size="sm"
            disabled={job.running}
            onClick={startExpansion}
            title={price ? undefined : "Estimate the cost first"}
          >
            Start round {nextRound}
          </Button>
        </div>
        {job.running && (
          <div
            aria-live="polite"
            className="mt-2 rounded-[var(--radius)] border border-[var(--border)] p-3 text-sm"
          >
            <p className="font-medium">Expansion running ({mode})</p>
            <p className="mt-1 tabular-nums text-[var(--muted-foreground)]">
              {typeof progress.done === "number" && typeof progress.selection === "number"
                ? `Checked ${progress.done} of ${progress.selection} selection papers.`
                : "Starting…"}
            </p>
            <Button variant="outline" size="sm" className="mt-2" onClick={() => void job.cancel()}>
              Cancel
            </Button>
          </div>
        )}
        {jobId && !job.running && job.job?.status === "done" && (
          <p aria-live="polite" className="mt-2 text-sm text-[var(--muted-foreground)]">
            Round {jobRound} finished.
            {typeof progress.resolved === "number"
              ? ` ${progress.resolved} new works resolved.`
              : ""}
          </p>
        )}
        {jobId && job.job?.status === "failed" && (
          <p role="alert" className="mt-2 text-sm text-[var(--destructive)]">
            {job.job.error || "The expansion failed."}
          </p>
        )}
      </section>

      {(view?.citing.length ?? 0) > 0 && (
        <section aria-labelledby="explore-citing-heading">
          <h2 id="explore-citing-heading" className="text-sm font-semibold">
            Citing works
          </h2>
          <ul className="mt-2 space-y-1 text-sm">
            {(view?.citing ?? []).map((stat) => (
              <li key={stat.work_id} className="flex flex-wrap items-center gap-2">
                <span className="max-w-72 truncate">
                  {titleById.get(stat.work_id) ?? `Work #${stat.work_id}`}
                </span>
                <span className="tabular-nums text-[var(--muted-foreground)]">
                  {stat.loaded.toLocaleString()} of {stat.total.toLocaleString()} citing works
                  loaded
                </span>
                {stat.loaded < stat.total && (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={job.running}
                    onClick={() => loadMoreCiting(stat)}
                  >
                    Load more
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      {rows.length === 0 ? (
        <p className="text-sm text-[var(--muted-foreground)]">
          No candidates yet. Run a round above to find work related to your selection.
        </p>
      ) : viewMode === "timeline" ? (
        <section aria-labelledby="explore-timeline-heading">
          <h2 id="explore-timeline-heading" className="text-sm font-semibold">
            Timeline
          </h2>
          <div className="mt-2">
            <CandidateTimeline
              rows={timelineRows}
              onSelect={(workId) => select({ kind: "paper", id: String(workId) })}
            />
          </div>
        </section>
      ) : viewMode === "graph" && graphData.nodes.length > 0 ? (
        <section aria-labelledby="explore-graph-heading">
          <h2 id="explore-graph-heading" className="mb-2 text-sm font-semibold">
            Network
          </h2>
          <React.Suspense
            fallback={<p className="text-sm text-[var(--muted-foreground)]">Loading the graph…</p>}
          >
            <CandidateGraph
              projectId={projectId}
              nodes={graphData.nodes}
              edges={graphData.edges}
              onSelect={(workId) => select({ kind: "paper", id: String(workId) })}
            />
          </React.Suspense>
          <p className="mt-1 text-xs text-[var(--muted-foreground)]">
            Showing {graphData.nodes.length} papers, the most connected first; the table view lists
            all candidates.
          </p>
        </section>
      ) : (
        <section aria-labelledby="explore-candidates-heading">
          <h2 id="explore-candidates-heading" className="text-sm font-semibold">
            Candidates
          </h2>
          <Table className="mt-2">
            <caption className="sr-only">
              Candidates ranked by their connection to your selection papers
            </caption>
            <TableHeader>
              <TableRow>
                {sortHead("title", "Title", "asc")}
                {sortHead("year", "Year", "desc")}
                {sortHead("round", "Round", "desc")}
                {SCORE_COLUMNS.map((column) =>
                  sortHead(
                    column.key,
                    column.label,
                    column.key === "combined" ? "asc" : "desc",
                    column.hint,
                  ),
                )}
                {sortHead(
                  "foundational",
                  "Foundational",
                  "asc",
                  "Rank within the older cohort, by link score (the Oignon foundational path). Rows outside the cohort show a dash.",
                )}
                {sortHead(
                  "recent",
                  "Recent",
                  "asc",
                  "Rank within the last three years' cohort, by link score (the Oignon recent path). Rows outside the cohort show a dash.",
                )}
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row, index) => (
                <TableRow
                  key={row.work_id}
                  ref={index === cursorRow ? cursorRef : undefined}
                  className={index === cursorRow ? "bg-[var(--muted)]" : undefined}
                >
                  <TableCell>
                    <button
                      type="button"
                      onClick={() => {
                        setCursor(index);
                        select({ kind: "paper", id: String(row.work_id) });
                      }}
                      className="text-left hover:text-[var(--primary-text)] hover:underline"
                    >
                      {row.title}
                    </button>
                    {row.is_retracted && (
                      <Badge variant="outline" className="ml-2">
                        Retracted
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">{row.year ?? "—"}</TableCell>
                  <TableCell className="text-right tabular-nums">{row.round}</TableCell>
                  {SCORE_COLUMNS.map((column) => (
                    <TableCell key={column.key} className="text-right tabular-nums">
                      {column.format(row)}
                    </TableCell>
                  ))}
                  <TableCell className="text-right tabular-nums">
                    {row.scores.band === "foundational" ? (row.scores.bandRank ?? "—") : "—"}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {row.scores.band === "recent" ? (row.scores.bandRank ?? "—") : "—"}
                  </TableCell>
                  <TableCell>
                    <div className="flex justify-end gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={setState.isPending}
                        onClick={() => applyState(row, "included")}
                      >
                        Include
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={setState.isPending}
                        onClick={() => applyState(row, "excluded")}
                      >
                        Exclude
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
      )}

      {selection.length >= 2 && (
        <section aria-labelledby="explore-connector-heading">
          <h2 id="explore-connector-heading" className="text-sm font-semibold">
            Connector
          </h2>
          <p className="mt-1 text-sm text-[var(--muted-foreground)]">
            Find the shortest citation paths that bridge two of your papers.
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <label htmlFor="connector-from" className="text-sm font-medium">
              From
            </label>
            <select
              id="connector-from"
              value={fromId}
              onChange={(e) => setFromId(e.target.value)}
              className="max-w-60 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1.5 text-sm"
            >
              <option value="">Pick a paper</option>
              {selection.map((paper) => (
                <option key={paper.work_id} value={paper.work_id}>
                  {paper.title.slice(0, 60)}
                </option>
              ))}
            </select>
            <label htmlFor="connector-to" className="text-sm font-medium">
              To
            </label>
            <select
              id="connector-to"
              value={toId}
              onChange={(e) => setToId(e.target.value)}
              className="max-w-60 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1.5 text-sm"
            >
              <option value="">Pick a paper</option>
              {selection.map((paper) => (
                <option key={paper.work_id} value={paper.work_id}>
                  {paper.title.slice(0, 60)}
                </option>
              ))}
            </select>
            <Button
              variant="outline"
              size="sm"
              disabled={!fromId || !toId || fromId === toId || connBusy}
              onClick={() => void runConnector()}
            >
              {connBusy ? "Searching…" : "Find paths"}
            </Button>
          </div>
          {paths && (
            <div className="mt-3 text-sm">
              {paths.paths.length === 0 ? (
                <p className="text-[var(--muted-foreground)]">
                  No citation path between these two in the stored edges.
                </p>
              ) : (
                <ol className="space-y-2">
                  {paths.paths.map((path, index) => (
                    <li
                      key={index}
                      className="rounded-[var(--radius)] border border-[var(--border)] p-2"
                    >
                      {path.path.map((workId, position) => {
                        const hop = position < path.hops.length ? path.hops[position] : null;
                        const title = titleById.get(workId) ?? `Work #${workId}`;
                        return (
                          <React.Fragment key={workId}>
                            {position > 0 && (
                              <span className="mx-1 text-[var(--muted-foreground)]">
                                {hop === "cites" ? "cites" : "is cited by"}
                              </span>
                            )}
                            <button
                              type="button"
                              onClick={() => select({ kind: "paper", id: String(workId) })}
                              className="hover:text-[var(--primary-text)] hover:underline"
                            >
                              {title.slice(0, 60)}
                            </button>
                          </React.Fragment>
                        );
                      })}
                    </li>
                  ))}
                </ol>
              )}
            </div>
          )}
        </section>
      )}
    </div>
  );
}

// Loaded on demand: sigma and graphology stay out of the initial bundle,
// and a hidden toggle never renders the module during SSR.
const CandidateGraph = React.lazy(() => import("./graph"));
