"use client";

import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useNextAction, useProject } from "@/components/mapper/workspace/project-context";
import { ApiError, mapperGet, mapperPatch, mapperPost } from "@/lib/mapper/api";
import type {
  BlockCount,
  CountsOut,
  PreviewOut,
  SuggestionsOut,
  TermCount,
} from "@/lib/mapper/query-api";
import {
  addNotTerm,
  addTermToConcept,
  isEmptyTree,
  newTerm,
  readTree,
  type QueryTree,
} from "@/lib/mapper/query-tree";

import { QueryCounts } from "./query-counts";
import { QueryEditor } from "./query-editor";
import { QueryExport } from "./query-export";
import { QueryHarvest } from "./query-harvest";
import { QuerySuggestions } from "./query-suggestions";
import { TERM_COUNTS_KEY } from "@/components/mapper/inspector";
import { useJob } from "@/lib/mapper/use-job";
import type { HarvestOut } from "@/lib/mapper/query-api";

/** The query stage: edit the tree, check live counts, revise from
suggestions, price and run the harvest, and export to other databases.
The tree auto-saves to the project (debounced); counts and suggestions
run on demand because they cost API calls. */
export default function Stage() {
  const { project } = useProject();
  const queryClient = useQueryClient();
  const projectId = project.id;

  const [tree, setTree] = React.useState<QueryTree>(() => readTree(project.query_tree));
  const [preview, setPreview] = React.useState<PreviewOut | null>(null);
  const [counts, setCounts] = React.useState<CountsOut | null>(null);
  const [suggestions, setSuggestions] = React.useState<SuggestionsOut | null>(null);
  const [latest, setLatest] = React.useState<HarvestOut | null>(null);
  const [jobId, setJobId] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState<"counts" | "suggest" | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const dirtyRef = React.useRef<QueryTree | null>(null);

  const loadLatest = React.useCallback(async () => {
    try {
      const data = await mapperGet<HarvestOut | null>(`/projects/${projectId}/harvest/latest`);
      setLatest(data);
    } catch {
      // no harvest yet; the panel stays empty
    }
  }, [projectId]);

  React.useEffect(() => {
    void loadLatest();
  }, [loadLatest]);

  // A finished harvest changes the project papers, so the shared poll
  // invalidates that query; the stage refetches its own summary.
  const job = useJob(projectId, jobId, { onDone: loadLatest });

  // Preview and save on tree edits; preview is local on the server, the
  // save keeps the stored tree for the next visit. The counts price
  // rides along (a free local call) so the bottom bar can show it.
  const { publish } = useNextAction();
  const [countsPrice, setCountsPrice] = React.useState<{
    usd: number;
    calls: Record<string, number>;
  } | null>(null);
  React.useEffect(() => {
    dirtyRef.current = tree;
    const timer = setTimeout(async () => {
      const current = dirtyRef.current;
      if (!current) return;
      try {
        await mapperPatch(`/projects/${projectId}`, { query_tree: current });
        const data = await mapperPost<PreviewOut>(`/projects/${projectId}/query/preview`, {
          tree: current,
        });
        setPreview(data);
        const priced = await mapperPost<{ usd: number; calls: Record<string, number> }>(
          `/projects/${projectId}/query/price`,
          { action: "counts", tree: current },
        );
        setCountsPrice(priced.usd > 0 ? priced : null);
      } catch {
        // keep the editor usable when a save fails; the next edit retries
      }
    }, 700);
    return () => clearTimeout(timer);
  }, [tree, projectId]);

  React.useEffect(() => {
    if (!countsPrice) {
      publish(null);
      return;
    }
    publish({ label: "Count hits", usd: countsPrice.usd, calls: countsPrice.calls });
    return () => publish(null);
  }, [countsPrice, publish]);

  const runCounts = async () => {
    setBusy("counts");
    setError(null);
    try {
      const data = await mapperPost<CountsOut>(`/projects/${projectId}/query/counts`, {
        tree,
      });
      setCounts(data);
      // Shared with the inspector so a selected term can show its coverage.
      queryClient.setQueryData<TermCount[]>(TERM_COUNTS_KEY(projectId), data.per_term);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 402
          ? "The server OpenAlex budget is used up for today; add your own key."
          : "The counts could not be fetched.",
      );
    } finally {
      setBusy(null);
    }
  };

  const runSuggestions = async () => {
    setBusy("suggest");
    setError(null);
    try {
      const data = await mapperPost<SuggestionsOut>(`/projects/${projectId}/query/suggest`, {
        tree,
      });
      setSuggestions(data);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 402
          ? "The server OpenAlex budget is used up for today; add your own key."
          : "Suggestions could not be fetched.",
      );
    } finally {
      setBusy(null);
    }
  };

  const blockLabels = React.useMemo(() => {
    const labels: Record<string, string> = {};
    for (const concept of tree.concepts) {
      labels[concept.id] = concept.label || `Block ${concept.id}`;
    }
    return labels;
  }, [tree.concepts]);

  const blockCounts = React.useMemo(() => {
    const map = new Map<string, BlockCount>();
    for (const row of counts?.per_block ?? []) map.set(row.id, row);
    return map;
  }, [counts]);

  const termCountMap = React.useMemo(() => {
    const map = new Map<string, TermCount>();
    for (const row of counts?.per_term ?? []) map.set(row.id, row);
    return map;
  }, [counts]);

  const empty = isEmptyTree(tree);

  return (
    <div className="mx-auto grid max-w-5xl gap-6 p-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold">Query</h2>
          {counts && !counts.empty && (
            <Badge variant="secondary">{counts.total.toLocaleString()} works in scope</Badge>
          )}
          <div className="ml-auto flex gap-2">
            <Button size="sm" disabled={empty || busy !== null} onClick={() => void runCounts()}>
              {busy === "counts" ? "Counting…" : "Count hits"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={empty || busy !== null}
              onClick={() => void runSuggestions()}
            >
              {busy === "suggest" ? "Reading results…" : "Suggest terms"}
            </Button>
          </div>
        </div>

        {error && <p className="text-sm text-[var(--destructive)]">{error}</p>}

        {preview && (
          <div className="rounded-[var(--radius)] border border-[var(--border)] p-3">
            <code className="block break-words text-xs">
              {preview.query_string || "No terms yet"}
            </code>
            <p className="mt-1 text-xs text-[var(--muted-foreground)]">
              Scope:{" "}
              {Object.entries(preview.scope)
                .map(([key, value]) => `${key}=${String(value)}`)
                .join(", ") || "none set"}
            </p>
          </div>
        )}

        <QueryEditor
          tree={tree}
          counts={blockCounts}
          termCounts={termCountMap}
          disabled={busy !== null}
          onChange={setTree}
        />
      </div>

      <div className="space-y-6">
        {counts && !counts.empty && (
          <section>
            <h3 className="mb-2 text-sm font-semibold">Counts</h3>
            <QueryCounts
              counts={counts}
              labels={blockLabels}
              disabled={busy !== null}
              onDisableBlock={(blockId) =>
                setTree({
                  ...tree,
                  concepts: tree.concepts.map((c) =>
                    c.id === blockId ? { ...c, enabled: false } : c,
                  ),
                })
              }
              onAddTerm={(text, blockId, mesh) =>
                setTree(
                  addTermToConcept(
                    tree,
                    blockId,
                    newTerm(
                      text,
                      "ta",
                      text.includes(" ") ? "phrase" : "stem",
                      mesh ? { mesh } : undefined,
                    ),
                  ),
                )
              }
            />
          </section>
        )}

        {suggestions && (
          <section>
            <h3 className="mb-2 text-sm font-semibold">Suggestions</h3>
            <QuerySuggestions
              suggestions={suggestions}
              tree={tree}
              onAddToBlock={(text, blockId, mode) =>
                setTree(addTermToConcept(tree, blockId, newTerm(text, "ta", mode)))
              }
              onAddNotTerm={(text, mode) => setTree(addNotTerm(tree, newTerm(text, "ta", mode)))}
            />
          </section>
        )}

        {job.running && (
          <section className="rounded-[var(--radius)] border border-[var(--border)] p-3 text-sm">
            <h3 className="font-medium">Harvest running</h3>
            <p className="mt-1 tabular-nums text-[var(--muted-foreground)]">
              {Number(job.job?.progress?.fetched ?? 0).toLocaleString()} of{" "}
              {Number(job.job?.progress?.total ?? 0).toLocaleString()} works,{" "}
              {Number(job.job?.progress?.added ?? 0).toLocaleString()} new
            </p>
            <Button variant="outline" size="sm" className="mt-2" onClick={() => void job.cancel()}>
              Cancel
            </Button>
          </section>
        )}
        {job.job?.status === "failed" && (
          <p className="text-sm text-[var(--destructive)]">
            {job.job.error || "The harvest failed."}
          </p>
        )}

        <section>
          <h3 className="mb-2 text-sm font-semibold">Harvest</h3>
          <p className="mb-2 text-xs text-[var(--muted-foreground)]">
            Runs the query and files every new work as a candidate for screening.
          </p>
          <QueryHarvest
            projectId={projectId}
            latest={latest}
            total={counts && !counts.empty ? counts.total : null}
            disabled={empty || job.running}
            onStarted={setJobId}
          />
        </section>

        <section>
          <h3 className="mb-2 text-sm font-semibold">Export</h3>
          <QueryExport
            projectId={projectId}
            queryString={preview?.query_string ?? ""}
            dialects={preview?.dialects}
          />
        </section>
      </div>
    </div>
  );
}
