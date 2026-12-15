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
import { useProject } from "@/components/mapper/workspace/project-context";
import { pickedGraphEdges, pickedGraphNodes } from "@/lib/mapper/explorer-graph";
import { ApiError, mapperGet, mapperPost, mapperPut } from "@/lib/mapper/api";
import { readTree } from "@/lib/mapper/query-tree";
import { scoreCandidates, suggestStopping, type Scored, type SortKey } from "@/lib/mapper/scoring";
import { useJob } from "@/lib/mapper/use-job";
import type { components } from "@/lib/api-types";

import type { GraphDatum } from "./graph";

type ExplorerOut = components["schemas"]["ExplorerOut"];
type ConnectorOut = components["schemas"]["ConnectorOut"];
type ExpandMode = components["schemas"]["ExploreIn"]["mode"];

type SortField = SortKey | "title" | "year" | "round";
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
  const boosts = React.useMemo(() => {
    const tree = readTree(project.query_tree);
    return tree.concepts
      .filter((c) => c.enabled)
      .map((c) =>
        c.terms
          .filter((t) => t.enabled)
          .map((t) => t.text.trim())
          .filter(Boolean)
          .join("|"),
      )
      .filter((boost) => boost);
  }, [project.query_tree]);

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
    mutationFn: ({ workId, state }: { workId: number; state: "included" | "excluded" }) =>
      mapperPut(`/projects/${projectId}/papers/${workId}`, { state }),
    onSuccess: refreshViews,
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

  const startExpansion = async () => {
    setStartError(null);
    try {
      const { job_id } = await mapperPost<{ job_id: string }>(`/projects/${projectId}/explore`, {
        mode,
        round: nextRound,
      });
      setJobRound(nextRound);
      setJobId(job_id);
    } catch (err) {
      setStartError(errorText(err, "The expansion could not start."));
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

  // Graph data, built only while the graph is shown.
  const [showGraph, setShowGraph] = React.useState(false);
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
        <div className="ml-auto">
          <Button
            variant={showGraph ? "outline" : "default"}
            size="sm"
            onClick={() => setShowGraph((value) => !value)}
            aria-pressed={showGraph}
          >
            {showGraph ? "Hide graph" : "Show graph"}
          </Button>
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
            onChange={(e) => setMode(e.target.value as ExpandMode)}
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
          <Button size="sm" disabled={job.running} onClick={() => void startExpansion()}>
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

      {rows.length === 0 ? (
        <p className="text-sm text-[var(--muted-foreground)]">
          No candidates yet. Run a round above to find work related to your selection.
        </p>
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
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <TableRow key={row.work_id}>
                  <TableCell>
                    <button
                      type="button"
                      onClick={() => select({ kind: "paper", id: String(row.work_id) })}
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
                  <TableCell>
                    <div className="flex justify-end gap-2">
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={setState.isPending}
                        onClick={() => setState.mutate({ workId: row.work_id, state: "included" })}
                      >
                        Include
                      </Button>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={setState.isPending}
                        onClick={() => setState.mutate({ workId: row.work_id, state: "excluded" })}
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

      {showGraph && graphData.nodes.length > 0 && (
        <section aria-labelledby="explore-graph-heading">
          <h2 id="explore-graph-heading" className="mb-2 text-sm font-semibold">
            Network
          </h2>
          <React.Suspense
            fallback={<p className="text-sm text-[var(--muted-foreground)]">Loading the graph…</p>}
          >
            <CandidateGraph
              nodes={graphData.nodes}
              edges={graphData.edges}
              onSelect={(workId) => select({ kind: "paper", id: String(workId) })}
            />
          </React.Suspense>
          <p className="mt-1 text-xs text-[var(--muted-foreground)]">
            Showing {graphData.nodes.length} papers, the most connected first; the table above lists
            all candidates.
          </p>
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
