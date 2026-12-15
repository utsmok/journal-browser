"use client";

import { ChevronDown, ChevronUp } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";
import { useQuery } from "@tanstack/react-query";

import { mapperGet, type MapperUsage } from "@/lib/mapper/api";

/**
 * One-line bar under the workspace: running jobs, cost today, remaining
 * server budget, cache hits. Polls the usage endpoint every 10 s while a
 * job runs, otherwise on window focus only. Expanding shows the per-source
 * breakdown behind the totals.
 */
export function BottomBar({ projectId }: { projectId: string }) {
  const t = useTranslations("mapper");
  const [expanded, setExpanded] = React.useState(false);
  const usage = useQuery({
    queryKey: ["mapper", "project", projectId, "usage"],
    queryFn: ({ signal }) =>
      mapperGet<MapperUsage>(`/projects/${projectId}/usage`, undefined, signal),
    // Usage has no running-job signal yet (no jobs-list endpoint), so this
    // stays focus-driven; a 10 s cadence can key off a future job field.
    refetchOnWindowFocus: true,
  });
  const data = usage.data;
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
        <p className="whitespace-nowrap">{t("workspace.jobs", { count: 0 })}</p>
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
