"use client";

import * as React from "react";

import { downloadBibtex, downloadRis, downloadText } from "@/components/mapper/map/downloads";
import {
  buildFindings,
  buildReportMarkdown,
  readCuration,
  REPORT_VIEW_LABELS,
  type CoverageFacts,
  type ReportViewId,
} from "@/components/mapper/map/report-findings";
import type { MapData } from "@/components/mapper/map/types";
import { useProject } from "@/components/mapper/workspace/project-context";
import { Button } from "@/components/ui/button";
import {
  ApiError,
  mapperGet,
  mapperPost,
  type MapperEvent,
  type MapperUsage,
} from "@/lib/mapper/api";
import type { CountsOut } from "@/lib/mapper/query-api";
import { formatInt } from "@/lib/format";

const EVENT_LABELS: Record<string, string> = {
  harvest: "Harvest run",
  map_harvest: "Map count harvest",
  map_build: "Map build",
  map_overrides: "Gap overrides saved",
  screening: "Screening label",
  state: "Paper state changed",
  "topics.crosswalk": "Topic crosswalk loaded",
};

/** One line of facts from an event payload: "total: 1,234; added: 31". */
function eventDetail(payload: Record<string, unknown>): string {
  return Object.entries(payload)
    .filter(([, value]) => value !== null && value !== undefined && value !== "")
    .map(([key, value]) => ({
      key,
      text: typeof value === "number" ? formatInt(value) : String(value),
    }))
    .map(({ key, text }) => `${key}: ${text}`)
    .join("; ");
}

function coverageFacts(counts: CountsOut): CoverageFacts {
  const covered = new Set<string>();
  for (const ids of Object.values(counts.core.per_block)) {
    for (const id of ids) covered.add(String(id));
  }
  const missed = counts.core.missed.length;
  return {
    total: counts.total,
    missed,
    coreCovered: covered.size,
    coreTotal: covered.size + missed,
  };
}

/** The report view: findings from templates over the computed map facts,
 * the Markdown/BibTeX/RIS downloads, and the project log with every
 * recorded query run, count and cost. */
export function Report({
  data,
  onShowView,
}: {
  data: MapData;
  onShowView: (view: ReportViewId) => void;
}) {
  const { project } = useProject();
  const projectId = project.id;

  const curation = React.useMemo(() => readCuration(project.settings), [project.settings]);

  const [coverage, setCoverage] = React.useState<CoverageFacts>(null);
  const [coverageBusy, setCoverageBusy] = React.useState(false);
  const [coverageError, setCoverageError] = React.useState<string | null>(null);

  const findings = buildFindings(data, curation, coverage);

  const runCoverage = React.useCallback(async () => {
    setCoverageBusy(true);
    setCoverageError(null);
    try {
      const counts = await mapperPost<CountsOut>(`/projects/${projectId}/query/counts`, {});
      setCoverage(coverageFacts(counts));
    } catch (err) {
      setCoverageError(
        err instanceof ApiError && err.status === 402
          ? "The server OpenAlex budget is used up for today; add your own key."
          : "The counts could not be fetched.",
      );
    } finally {
      setCoverageBusy(false);
    }
  }, [projectId]);

  const [logOpen, setLogOpen] = React.useState(false);
  const [log, setLog] = React.useState<{ events: MapperEvent[]; usage: MapperUsage } | null>(null);
  const [logError, setLogError] = React.useState(false);
  React.useEffect(() => {
    if (!logOpen || log) return;
    let cancelled = false;
    void (async () => {
      try {
        const [events, usage] = await Promise.all([
          mapperGet<MapperEvent[]>(`/projects/${projectId}/events`, { limit: 200 }),
          mapperGet<MapperUsage>(`/projects/${projectId}/usage`),
        ]);
        if (!cancelled) setLog({ events, usage });
      } catch {
        if (!cancelled) setLogError(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [logOpen, log, projectId]);

  const downloadMarkdown = React.useCallback(() => {
    downloadText(
      "map-report.md",
      buildReportMarkdown(data, curation, coverage, project.name),
      "text/markdown;charset=utf-8",
    );
  }, [data, curation, coverage, project.name]);

  return (
    <div className="space-y-6">
      <section className="space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold">Findings</h2>
            <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
              Every sentence comes from the counted numbers in this map; nothing is generated.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              variant="outline"
              size="sm"
              className="h-7 px-2 text-xs"
              onClick={downloadMarkdown}
            >
              Download report (Markdown)
            </Button>
            <Button
              variant="outline"
              size="sm"
              className="h-7 px-2 text-xs"
              onClick={() => downloadBibtex(data.papers, "map-works.bib")}
            >
              Download BibTeX
            </Button>
            <Button
              variant="outline"
              size="sm"
              className="h-7 px-2 text-xs"
              onClick={() => void downloadRis(data.papers, "map-works.ris")}
            >
              Download RIS
            </Button>
          </div>
        </div>
        <ol className="max-w-prose space-y-2">
          {findings.map((finding, index) => (
            <li key={`${finding.view}-${index}`} className="text-sm leading-relaxed">
              {finding.sentence}{" "}
              <button
                type="button"
                className="whitespace-nowrap text-xs text-[var(--primary-text)] underline underline-offset-2"
                onClick={() => onShowView(finding.view)}
              >
                Show {REPORT_VIEW_LABELS[finding.view]}
              </button>
            </li>
          ))}
        </ol>
      </section>

      <section className="max-w-prose space-y-2">
        <h2 className="text-sm font-semibold">Query coverage</h2>
        <p className="text-xs text-[var(--muted-foreground)]">
          Runs the live counts from the query stage and checks them against your core papers. The
          calls are priced like counts runs.
        </p>
        {!coverage && (
          <Button variant="outline" size="sm" onClick={() => void runCoverage()}>
            {coverageBusy ? "Counting…" : "Compute coverage"}
          </Button>
        )}
        {coverageError && <p className="text-sm text-[var(--destructive)]">{coverageError}</p>}
      </section>

      <details
        className="max-w-prose rounded-[var(--radius)] border border-[var(--border)] p-3"
        open={logOpen}
        onToggle={(event) => setLogOpen((event.target as HTMLDetailsElement).open)}
      >
        <summary className="cursor-pointer text-sm font-medium">Project log</summary>
        <div className="mt-3 space-y-3">
          {logError && (
            <p className="text-sm text-[var(--destructive)]">The log could not be loaded.</p>
          )}
          {log && (
            <>
              <div>
                <h3 className="text-sm font-medium">Costs today</h3>
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                  ${log.usage.cost_today.toFixed(2)} spent, {formatInt(log.usage.cache_hits_today)}{" "}
                  cache hits.
                </p>
                <ul className="mt-1 space-y-0.5">
                  {log.usage.rows.map((row) => (
                    <li key={`${row.source}-${row.call_class}`} className="text-xs">
                      {row.source} ({row.call_class}): {formatInt(row.calls)} calls, $
                      {row.cost_usd.toFixed(2)}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <h3 className="text-sm font-medium">Events</h3>
                <ul className="mt-1 space-y-1">
                  {log.events.map((event) => {
                    const detail = eventDetail(event.payload);
                    return (
                      <li key={event.id} className="text-xs leading-relaxed">
                        <span className="tabular-nums text-[var(--muted-foreground)]">
                          {new Date(event.created_at).toLocaleString("en")}
                        </span>{" "}
                        <span className="font-medium">
                          {EVENT_LABELS[event.kind] ?? event.kind}
                        </span>
                        {detail && (
                          <span className="text-[var(--muted-foreground)]"> {detail}</span>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </div>
            </>
          )}
        </div>
      </details>
    </div>
  );
}
