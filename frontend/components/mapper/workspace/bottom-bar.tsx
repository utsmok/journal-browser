"use client";

import { ChevronDown, ChevronUp, TriangleAlert } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";
import { useQuery } from "@tanstack/react-query";

import {
  mapperGet,
  type MapperDegradedRouting,
  type MapperJob,
  type MapperUsage,
} from "@/lib/mapper/api";
import { useNextAction } from "@/components/mapper/workspace/project-context";

/** Per-round new-include rows from the explorer (GET /explore/rounds;
 * stored data, no cost). Typed locally: the route lands with the next
 * schema regen. */
type MapperRounds = { rounds: { round: number; new_includes: number }[] };

/** "100 search, 10 list" from the calls map, the same shape every price
 * preview publishes. */
export function callsText(calls: Record<string, number>): string {
  return Object.entries(calls)
    .filter(([, count]) => count > 0)
    .map(([kind, count]) => `${count} ${kind}`)
    .join(", ");
}

/**
 * One-line bar under the workspace: running jobs, the price of the
 * action the current stage offers, new includes of the latest explorer
 * round, a warning when doi.org routing degraded, cost today, remaining
 * server budget, cache hits. Jobs and rounds poll every 10 s while the
 * window has focus; usage follows them while a job runs, otherwise on
 * window focus. Expanding shows the per-source breakdown.
 */
export function BottomBar({ projectId }: { projectId: string }) {
  const t = useTranslations("mapper");
  const [expanded, setExpanded] = React.useState(false);
  const nextAction = useNextAction();

  const jobs = useQuery({
    queryKey: ["mapper", "project", projectId, "jobs"],
    queryFn: ({ signal }) =>
      mapperGet<MapperJob[]>(`/projects/${projectId}/jobs`, undefined, signal),
    refetchInterval: 10_000,
    refetchIntervalInBackground: false,
  });
  const running = jobs.data?.length ?? 0;

  const usage = useQuery({
    queryKey: ["mapper", "project", projectId, "usage"],
    queryFn: ({ signal }) =>
      mapperGet<MapperUsage>(`/projects/${projectId}/usage`, undefined, signal),
    refetchInterval: running > 0 ? 10_000 : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
  const rounds = useQuery({
    queryKey: ["mapper", "project", projectId, "explore-rounds"],
    queryFn: ({ signal }) =>
      mapperGet<MapperRounds>(`/projects/${projectId}/explore/rounds`, undefined, signal),
    refetchInterval: 10_000,
    refetchIntervalInBackground: false,
  });
  const data = usage.data;
  const degraded = data?.routing_degraded ?? null;
  const latestRound = rounds.data?.rounds.at(-1) ?? null;
  const bySource = React.useMemo(() => {
    const totals = new Map<string, { calls: number; cost_usd: number; cache_hits: number }>();
    for (const row of data?.rows ?? []) {
      const total = totals.get(row.source) ?? { calls: 0, cost_usd: 0, cache_hits: 0 };
      total.calls += row.calls;
      total.cost_usd += row.cost_usd;
      total.cache_hits += row.cache_hits;
      totals.set(row.source, total);
    }
    return [...totals.entries()];
  }, [data]);

  return (
    <footer className="shrink-0 border-t border-[var(--border)] bg-[var(--card)]">
      <div className="flex items-center gap-4 px-3 py-1.5 text-xs text-[var(--muted-foreground)]">
        <p className="whitespace-nowrap">{t("workspace.jobs", { count: running })}</p>
        {nextAction.price && (
          <p className="whitespace-nowrap">
            {t("workspace.nextAction")}: {nextAction.price.label}{" "}
            <span className="font-medium text-[var(--foreground)]">
              ${nextAction.price.usd.toFixed(4)}
            </span>{" "}
            ({callsText(nextAction.price.calls)}
            {nextAction.price.pages ? `, ${nextAction.price.pages} pages` : ""})
          </p>
        )}
        {latestRound && (
          <p className="whitespace-nowrap">
            {t("workspace.newIncludes", {
              count: latestRound.new_includes,
              round: latestRound.round,
            })}
          </p>
        )}
        {degraded && <DegradedRoutingWarning degraded={degraded} />}
        <p className="whitespace-nowrap">
          {t("workspace.costToday")}:{" "}
          <span className="font-medium text-[var(--foreground)]">
            {data ? `$${data.cost_today.toFixed(2)}` : "…"}
          </span>
        </p>
        <p className="whitespace-nowrap">
          {t("workspace.budgetLeft")}:{" "}
          <span className="font-medium text-[var(--foreground)]">
            {data
              ? data.server_remaining_usd != null
                ? `$${data.server_remaining_usd.toFixed(2)}`
                : "—"
              : "…"}
          </span>
        </p>
        <p className="whitespace-nowrap">
          {t("workspace.cacheHits")}:{" "}
          <span className="font-medium text-[var(--foreground)]">
            {data ? String(data.cache_hits_today) : "…"}
          </span>
        </p>
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          aria-expanded={expanded}
          className="ml-auto inline-flex items-center gap-1 rounded-[var(--radius)] px-2 py-1 hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
        >
          {expanded ? (
            <>
              <ChevronDown className="size-3.5" aria-hidden />
              {t("workspace.hideUsage")}
            </>
          ) : (
            <>
              <ChevronUp className="size-3.5" aria-hidden />
              {t("workspace.showUsage")}
            </>
          )}
        </button>
      </div>
      {expanded && (
        <div className="border-t border-[var(--border)] px-3 py-2">
          <h3 className="text-xs font-semibold">{t("workspace.usageHeading")}</h3>
          {bySource.length > 0 ? (
            <table className="mt-1 w-full max-w-md text-xs">
              <thead>
                <tr className="text-left text-[var(--muted-foreground)]">
                  <th scope="col" className="py-0.5 pr-3 font-medium">
                    {t("workspace.sourceColumn")}
                  </th>
                  <th scope="col" className="py-0.5 pr-3 font-medium">
                    {t("workspace.callsColumn")}
                  </th>
                  <th scope="col" className="py-0.5 pr-3 font-medium">
                    {t("workspace.costColumn")}
                  </th>
                  <th scope="col" className="py-0.5 font-medium">
                    {t("workspace.cacheHits")}
                  </th>
                </tr>
              </thead>
              <tbody>
                {bySource.map(([source, row]) => (
                  <tr key={source} className="border-t border-[var(--border)]">
                    <td className="py-0.5 pr-3">{source}</td>
                    <td className="py-0.5 pr-3">{row.calls}</td>
                    <td className="py-0.5 pr-3">${row.cost_usd.toFixed(4)}</td>
                    <td className="py-0.5">{row.cache_hits}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("workspace.noUsage")}</p>
          )}
        </div>
      )}
    </footer>
  );
}

/** The degraded-routing warning: recent works lookups fell back to
 * all-sources routing because the doi.org agency lookup failed. */
function DegradedRoutingWarning({ degraded }: { degraded: MapperDegradedRouting }) {
  const t = useTranslations("mapper");
  return (
    <p
      className="inline-flex items-center gap-1 whitespace-nowrap font-medium text-[var(--warning,#b45309)]"
      title={
        degraded.error
          ? `${t("workspace.routingDegraded")}: ${degraded.error}`
          : t("workspace.routingDegraded")
      }
    >
      <TriangleAlert className="size-3.5" aria-hidden />
      {t("workspace.routingDegraded")}
    </p>
  );
}
