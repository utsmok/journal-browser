"use client";

import { X } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { LineChart, type LineSeries } from "@/components/charts/line-chart";
import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import { CitedEmpty, CitedError, NO_PUBLISHER_ID, pct } from "@/components/cited/shared";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { StatusMessage } from "@/components/ui/status-message";
import { useCitedScenario } from "@/hooks/use-api";
import type { CitedScenarioRow } from "@/lib/api";
import { formatInt } from "@/lib/format";
import { cn } from "@/lib/utils";

/** The Pareto curve stops here; staff negotiate with the large end, and
 * the exact ranks the text quotes always cover the whole list. */
const PARETO_MAX = 50;

/** A deal needs a counterparty with a name: the unknown publisher
 * (`none`) and the no-publisher bundle of repositories cannot be picked. */
function isPickableId(id: string | null | undefined): id is string {
  return id != null && id !== "none" && id !== NO_PUBLISHER_ID;
}

export type ScenarioQuickPick = { id: string; name: string; uncovered: number };

type ScenarioStats = {
  totalUncovered: number;
  pickedCount: number;
  pickedUncovered: number;
  pickedShare: number;
  remainingUncovered: number;
  /** Cumulative uncovered share over the publishers sorted by uncovered
   * references. */
  pareto: { n: number; share: number }[];
  /** Smallest prefix of that list whose share reaches the picked share. */
  sizeRank: number;
};

/** What picking `pick` would cover, computed in the browser: every
 * serial reference has exactly one top publisher, so the per-publisher
 * uncovered counts add up. The rows come from `/cited/scenario`, which
 * ranks publishers by uncovered serial references. */
function computeScenario(
  rows: CitedScenarioRow[],
  totalUncovered: number,
  pick: string[],
): ScenarioStats {
  const picked = new Set(pick);
  const bySize = [...rows]
    .filter((row) => isPickableId(row.publisher_id))
    .sort((a, b) => b.needs_access_uncovered - a.needs_access_uncovered);

  const pareto: { n: number; share: number }[] = [];
  let cumulative = 0;
  for (const [i, row] of bySize.entries()) {
    cumulative += row.needs_access_uncovered;
    pareto.push({ n: i + 1, share: totalUncovered > 0 ? cumulative / totalUncovered : 0 });
  }

  let pickedCount = 0;
  let pickedUncovered = 0;
  for (const row of rows) {
    if (isPickableId(row.publisher_id) && picked.has(row.publisher_id)) {
      pickedCount++;
      pickedUncovered += row.needs_access_uncovered;
    }
  }
  const pickedShare = totalUncovered > 0 ? pickedUncovered / totalUncovered : 0;
  const sizeRank =
    pickedShare <= 0 ? 0 : (pareto.find((point) => point.share >= pickedShare)?.n ?? bySize.length);
  return {
    totalUncovered,
    pickedCount,
    pickedUncovered,
    pickedShare,
    remainingUncovered: totalUncovered - pickedUncovered,
    pareto,
    sizeRank,
  };
}

function StatCard({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-xs font-medium text-[var(--muted-foreground)]">{label}</p>
        <p className="mt-1 text-2xl font-bold tabular-nums">{value}</p>
        {sub && <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">{sub}</p>}
      </CardContent>
    </Card>
  );
}

/** The deal scenario at the bottom of the Gaps view: pick publishers
 * from the list without read access and see how much of the uncovered
 * serial references a deal with them would cover, against the Pareto
 * curve. The picked set lives in the URL (`pick`), so a scenario can be
 * shared. */
export function ScenarioPanel({
  params,
  update,
  quickPicks,
}: {
  params: CitedParams;
  update: UpdateCitedParams;
  quickPicks: ScenarioQuickPick[];
}) {
  const t = useTranslations("cited");

  const [query, setQuery] = React.useState("");
  const scenario = useCitedScenario(params.filters, params.unit);
  const rows = React.useMemo(() => scenario.data?.rows ?? [], [scenario.data]);
  const totalUncovered = scenario.data?.total_needs_access_uncovered ?? 0;
  const excluded = scenario.data?.excluded;
  const stats = React.useMemo(
    () => computeScenario(rows, totalUncovered, params.pick),
    [rows, totalUncovered, params.pick],
  );

  const nameOf = React.useMemo(() => {
    const map = new Map<string, string>();
    for (const row of rows) {
      if (row.publisher_id) map.set(row.publisher_id, row.publisher_name ?? row.publisher_id);
    }
    return map;
  }, [rows]);

  const q = query.trim().toLowerCase();
  const matches = q
    ? rows
        .filter(
          (row) =>
            isPickableId(row.publisher_id) && (row.publisher_name ?? "").toLowerCase().includes(q),
        )
        .slice(0, 20)
    : [];

  const togglePick = (id: string) => {
    const next = params.pick.includes(id)
      ? params.pick.filter((picked) => picked !== id)
      : [...params.pick, id];
    update({ pick: next });
  };

  const paretoLines: LineSeries[] =
    stats.pareto.length > 0
      ? [
          {
            id: "pareto",
            label: t("tabs.gaps.scenario.paretoSeries"),
            color: "var(--primary)",
            points: stats.pareto
              .slice(0, PARETO_MAX)
              .map((point) => ({ x: point.n, y: point.share * 100 })),
          },
        ]
      : [];

  return (
    <section aria-labelledby="cited-scenario-title" className="mt-8">
      <h2 id="cited-scenario-title" className="text-base font-semibold">
        {t("tabs.gaps.scenario.title")}
      </h2>
      <p className="mt-1 max-w-prose text-sm text-[var(--muted-foreground)]">
        {t("tabs.gaps.scenario.intro")}
      </p>
      <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
        {t("tabs.gaps.scenario.unitNote")}
      </p>

      {quickPicks.length > 0 && (
        <div className="mt-3">
          <p className="text-xs font-medium text-[var(--muted-foreground)]">
            {t("tabs.gaps.scenario.quickPickLabel")}
          </p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {quickPicks.map((pick) => {
              const picked = params.pick.includes(pick.id);
              return (
                <button
                  key={pick.id}
                  type="button"
                  aria-pressed={picked}
                  onClick={() => togglePick(pick.id)}
                  className={cn(
                    "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]",
                    picked
                      ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                      : "border-[var(--border)] bg-[var(--card)] text-[var(--foreground)] hover:bg-[var(--muted)]",
                  )}
                >
                  <span>{pick.name}</span>
                  <span
                    className={cn(
                      "tabular-nums",
                      picked ? "opacity-85" : "text-[var(--muted-foreground)]",
                    )}
                  >
                    {formatInt(pick.uncovered)}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}

      <div className="mt-3 flex flex-wrap items-start gap-x-8 gap-y-3">
        <div className="min-w-0 max-w-sm flex-1">
          <label htmlFor="cited-scenario-search" className="sr-only">
            {t("tabs.gaps.scenario.searchLabel")}
          </label>
          <Input
            id="cited-scenario-search"
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("tabs.gaps.scenario.searchPlaceholder")}
          />
          {matches.length > 0 && (
            <ul className="mt-2 divide-y divide-[var(--border)] rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] text-sm">
              {matches.map((row) => {
                const picked = params.pick.includes(row.publisher_id ?? "");
                return (
                  <li key={row.publisher_id ?? row.publisher_name}>
                    <button
                      type="button"
                      onClick={() => row.publisher_id && togglePick(row.publisher_id)}
                      aria-pressed={picked}
                      className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left hover:bg-[var(--muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--ring)]"
                    >
                      <span className="min-w-0 truncate">{row.publisher_name}</span>
                      <span className="shrink-0 text-xs tabular-nums text-[var(--muted-foreground)]">
                        {formatInt(row.needs_access_uncovered)}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
          <StatusMessage variant="status" className="mt-2 text-xs text-[var(--muted-foreground)]">
            {q && matches.length === 0 ? t("tabs.gaps.scenario.noMatches") : null}
          </StatusMessage>
        </div>

        <div className="min-w-0 flex-1">
          <p className="text-xs font-medium text-[var(--muted-foreground)]">
            {t("tabs.gaps.scenario.pickedLabel", { count: params.pick.length })}
          </p>
          {params.pick.length === 0 ? (
            <p className="mt-1 text-sm text-[var(--muted-foreground)]">
              {t("tabs.gaps.scenario.pickedNone")}
            </p>
          ) : (
            <ul className="mt-1 flex flex-wrap gap-1.5">
              {params.pick.map((id) => {
                const name = nameOf.get(id) ?? id;
                return (
                  <li key={id}>
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-7 gap-1 px-2 text-xs"
                      onClick={() => togglePick(id)}
                      aria-label={t("tabs.gaps.scenario.removeTitle", { name })}
                    >
                      <X aria-hidden className="size-3" />
                      {name}
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>

      <div className="relative mt-4">
        <LoadingBar active={scenario.isFetching && !scenario.isPending} />
        {scenario.isPending && <ListSkeletonRows rows={4} />}
        {scenario.isError && <CitedError error={scenario.error} retry={() => scenario.refetch()} />}
        {scenario.data && rows.length === 0 && (
          <CitedEmpty
            message={t("tabs.gaps.scenario.empty")}
            hasFilters={hasActiveCitedFilters(params)}
            onClear={() => update({ filters: {} })}
          />
        )}
      </div>

      {scenario.data && rows.length > 0 && (
        <>
          <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              label={t("tabs.gaps.scenario.totalCard")}
              value={formatInt(stats.totalUncovered)}
              sub={
                excluded
                  ? t("tabs.gaps.scenario.excludedSub", {
                      book: formatInt(excluded.book ?? 0),
                      repository: formatInt(excluded.repository ?? 0),
                      unknown: formatInt(excluded.unknown ?? 0),
                    })
                  : undefined
              }
            />
            <StatCard
              label={t("tabs.gaps.scenario.pickedCard")}
              value={formatInt(stats.pickedCount)}
              sub={t("tabs.gaps.scenario.pickedCardSub", { count: formatInt(params.pick.length) })}
            />
            <StatCard
              label={t("tabs.gaps.scenario.coveredCard")}
              value={formatInt(stats.pickedUncovered)}
              sub={t("tabs.gaps.scenario.coveredSub", {
                share: pct(stats.pickedShare),
                remaining: formatInt(stats.remainingUncovered),
              })}
            />
            <StatCard
              label={t("tabs.gaps.scenario.rankCard")}
              value={formatInt(stats.sizeRank)}
              sub={t("tabs.gaps.scenario.rankSub", { share: pct(stats.pickedShare) })}
            />
          </div>

          {paretoLines.length > 0 && (
            <Card className="relative mt-4">
              <CardContent className="pt-6">
                <LineChart
                  series={paretoLines}
                  scatterMarker={
                    stats.pickedCount > 0
                      ? {
                          x: Math.min(stats.pickedCount, PARETO_MAX),
                          y: stats.pickedShare * 100,
                          label: t("tabs.gaps.scenario.paretoPicked", {
                            count: stats.pickedCount,
                            share: pct(stats.pickedShare),
                          }),
                        }
                      : undefined
                  }
                  xTickStep={10}
                  yLabel="%"
                  formatValue={(value) => `${value.toFixed(1).replace(/\.0$/, "")}%`}
                  ariaLabel={t("tabs.gaps.scenario.paretoAria")}
                />
                <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                  {t("tabs.gaps.scenario.paretoCaption")}
                </p>
              </CardContent>
            </Card>
          )}
        </>
      )}
    </section>
  );
}
