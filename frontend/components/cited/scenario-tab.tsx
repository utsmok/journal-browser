"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import { LineChart, type LineSeries } from "@/components/charts/line-chart";
import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import {
  CitedEmpty,
  CitedError,
  needsDefKey,
  NO_PUBLISHER_ID,
  pct,
  publisherRowLabel,
  useCitedUnitLabels,
} from "@/components/cited/shared";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { useCitedScenario } from "@/hooks/use-api";
import type { CitedScenarioRow } from "@/lib/api";
import { formatInt } from "@/lib/format";
import { cn } from "@/lib/utils";
import { X } from "lucide-react";

/** The Pareto curve stops here; staff negotiate with the large end, and
 * the exact ranks the text quotes always cover the whole list. */
const PARETO_MAX = 50;

/** A deal needs a counterparty with a name: the unknown publisher
 * (`none`) and the no-publisher bundle of repositories cannot be picked. */
function isPickableId(id: string | null | undefined): id is string {
  return id != null && id !== "none" && id !== NO_PUBLISHER_ID;
}

/** One publisher row, narrowed to what the scenario arithmetic needs. */
export type ScenarioRow = {
  publisher_id?: string | null;
  publisher_name?: string | null;
  references: number;
  needs_access: number;
  needs_access_uncovered: number;
  in_deal: number;
  deal?: CitedScenarioRow["deal"];
};

export type ScenarioPoint = { n: number; share: number };

export type Scenario = {
  publishers: number;
  references: number;
  needs: number;
  pickedCount: number;
  pickedReferences: number;
  pickedReferencesShare: number;
  pickedNeeds: number;
  pickedNeedsShare: number;
  /** Picked publishers that already sit under a current deal. */
  pickedWithDeal: number;
  /** Needs access at publishers without a current deal: the gap a new
   * deal would fill. */
  openNeeds: number;
  openReferences: number;
  openPickedNeeds: number;
  openPickedNeedsShare: number;
  /** Cumulative needs-access share over the publishers sorted by size. */
  pareto: ScenarioPoint[];
  /** Publishers that reach the picked share when chosen by size alone. */
  sizeRank: number;
};

/** What a deal with `pick` would cover, computed in the browser: every
 * reference has exactly one top publisher, so per-publisher numbers add
 * up. The `needs_access` counts follow the need switch already applied by
 * the publishers request. The `open*` figures restrict the denominator to
 * publishers without a current deal, so "after" is the share of the
 * remaining gap the picked set would cover. `sizeRank` is the smallest
 * prefix of the size-sorted list whose cumulative share reaches the
 * picked share. */
export function computeScenario(rows: ScenarioRow[], pick: string[]): Scenario {
  const picked = new Set(pick);
  const pickableBySize = [...rows]
    .filter((row) => isPickableId(row.publisher_id))
    .sort((a, b) => b.needs_access - a.needs_access || b.references - a.references);
  const references = rows.reduce((n, r) => n + r.references, 0);
  const needs = rows.reduce((n, r) => n + r.needs_access, 0);
  let pickedCount = 0;
  let pickedReferences = 0;
  let pickedNeeds = 0;
  let pickedWithDeal = 0;
  let openReferences = 0;
  let openNeeds = 0;
  let openPickedNeeds = 0;
  for (const row of rows) {
    const pickable = isPickableId(row.publisher_id);
    const isPicked = pickable && row.publisher_id != null && picked.has(row.publisher_id);
    if (isPicked) {
      pickedCount++;
      pickedReferences += row.references;
      pickedNeeds += row.needs_access;
      if (row.deal) pickedWithDeal++;
      openPickedNeeds += row.needs_access_uncovered;
    }
    if (pickable) {
      openNeeds += row.needs_access_uncovered;
      openReferences += Math.max(0, row.references - row.in_deal);
    }
  }
  const pareto: ScenarioPoint[] = [];
  let cumulative = 0;
  for (const [i, row] of pickableBySize.entries()) {
    cumulative += row.needs_access;
    pareto.push({ n: i + 1, share: needs > 0 ? cumulative / needs : 0 });
  }
  const pickedNeedsShare = needs > 0 ? pickedNeeds / needs : 0;
  const openPickedNeedsShare = openNeeds > 0 ? openPickedNeeds / openNeeds : 0;
  const sizeRank =
    pickedNeedsShare <= 0
      ? 0
      : (pareto.find((point) => point.share >= pickedNeedsShare)?.n ?? pickableBySize.length);
  return {
    publishers: rows.length,
    references,
    needs,
    pickedCount,
    pickedReferences,
    pickedReferencesShare: references > 0 ? pickedReferences / references : 0,
    pickedNeeds,
    pickedNeedsShare,
    pickedWithDeal,
    openNeeds: Math.round(openNeeds),
    openReferences: Math.round(openReferences),
    openPickedNeeds: Math.round(openPickedNeeds),
    openPickedNeedsShare,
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

/** Scenario tab: pick publishers and see what a deal with them would
 * cover, before and after the read access the university already has,
 * against the Pareto curve of all publishers. The picked set lives in the
 * URL (`pick`), so a scenario can be shared. */
export function ScenarioTab({
  params,
  update,
}: {
  params: CitedParams;
  update: UpdateCitedParams;
}) {
  const t = useTranslations("cited");
  const unitLabels = useCitedUnitLabels();

  const [query, setQuery] = React.useState("");
  const all = useCitedScenario(params.filters, params.unit);
  const rows = React.useMemo(() => all.data?.rows ?? [], [all.data]);
  const scenario = React.useMemo(() => computeScenario(rows, params.pick), [rows, params.pick]);

  const topUncovered = React.useMemo(
    () =>
      [...rows]
        .filter((row) => isPickableId(row.publisher_id) && row.needs_access_uncovered > 0)
        .sort((a, b) => b.needs_access_uncovered - a.needs_access_uncovered)
        .slice(0, 15),
    [rows],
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
    scenario.pareto.length > 0
      ? [
          {
            id: "pareto",
            label: t("tabs.scenario.paretoSeries"),
            color: "var(--primary)",
            points: scenario.pareto
              .slice(0, PARETO_MAX)
              .map((point) => ({ x: point.n, y: point.share * 100 })),
          },
        ]
      : [];

  const unit = unitLabels[params.unit];

  return (
    <div>
      <section aria-labelledby="cited-scenario-title">
        <h2 id="cited-scenario-title" className="text-base font-semibold">
          {t("tabs.scenario.title")}
        </h2>
        <p className="mt-1 max-w-prose text-sm text-[var(--muted-foreground)]">
          {t("tabs.scenario.intro")}
        </p>
        <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
          {t("tabs.scenario.noDealNote")}
        </p>
        {(params.unit === "citing" || params.unit === "authors") && (
          <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
            {t("tabs.scenario.nonAdditiveNote", { unit: unitLabels[params.unit] })}
          </p>
        )}

        {topUncovered.length > 0 && (
          <div className="mt-3">
            <p className="text-xs font-medium text-[var(--muted-foreground)]">
              {t("tabs.scenario.quickPickLabel")}
            </p>
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {topUncovered.map((row) => {
                const id = row.publisher_id as string;
                const picked = params.pick.includes(id);
                return (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={picked}
                    onClick={() => togglePick(id)}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]",
                      picked
                        ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                        : "border-[var(--border)] bg-[var(--card)] text-[var(--foreground)] hover:bg-[var(--muted)]",
                    )}
                  >
                    <span>{publisherRowLabel(row.publisher_id, row.publisher_name, t)}</span>
                    <span
                      className={cn(
                        "tabular-nums",
                        picked ? "opacity-85" : "text-[var(--muted-foreground)]",
                      )}
                    >
                      {formatInt(row.needs_access_uncovered)}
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
              {t("tabs.scenario.searchLabel")}
            </label>
            <Input
              id="cited-scenario-search"
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("tabs.scenario.searchPlaceholder")}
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
                          {formatInt(row.needs_access)}
                        </span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
            {q && matches.length === 0 && (
              <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                {t("tabs.scenario.noMatches")}
              </p>
            )}
          </div>

          <div className="min-w-0 flex-1">
            <p className="text-xs font-medium text-[var(--muted-foreground)]">
              {t("tabs.scenario.pickedLabel", { count: params.pick.length })}
            </p>
            {params.pick.length === 0 ? (
              <p className="mt-1 text-sm text-[var(--muted-foreground)]">
                {t("tabs.scenario.pickedNone")}
              </p>
            ) : (
              <ul className="mt-1 flex flex-wrap gap-1.5">
                {params.pick.map((id) => (
                  <li key={id}>
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-7 gap-1 px-2 text-xs"
                      onClick={() => togglePick(id)}
                      title={t("tabs.scenario.removeTitle", { name: nameOf.get(id) ?? id })}
                    >
                      <X aria-hidden className="size-3" />
                      {nameOf.get(id) ?? id}
                    </Button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>

        <div className="relative mt-4">
          <LoadingBar active={all.isFetching && !all.isPending} />
          {all.isPending && <ListSkeletonRows rows={4} />}
          {all.isError && <CitedError error={all.error} retry={() => all.refetch()} />}
          {all.data && rows.length === 0 && (
            <CitedEmpty
              message={t("tabs.scenario.empty")}
              hasFilters={hasActiveCitedFilters(params)}
              onClear={() => update({ filters: {} })}
            />
          )}
        </div>

        {all.data && rows.length > 0 && (
          <>
            <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <StatCard
                label={t("tabs.scenario.refsCard")}
                value={formatInt(scenario.pickedReferences)}
                sub={t("tabs.scenario.refsSub", {
                  share: pct(scenario.pickedReferencesShare),
                  total: formatInt(scenario.references),
                })}
              />
              <StatCard
                label={t("tabs.scenario.beforeCard")}
                value={pct(scenario.pickedNeedsShare)}
                sub={t("tabs.scenario.beforeSub", { count: formatInt(scenario.pickedNeeds) })}
              />
              <StatCard
                label={t("tabs.scenario.afterCard")}
                value={pct(scenario.openPickedNeedsShare)}
                sub={t("tabs.scenario.afterSub", {
                  count: formatInt(scenario.openPickedNeeds),
                  open: formatInt(scenario.openNeeds),
                  unit,
                })}
              />
              <StatCard
                label={t("tabs.scenario.rankCard")}
                value={formatInt(scenario.sizeRank)}
                sub={t("tabs.scenario.rankSub", { share: pct(scenario.pickedNeedsShare) })}
              />
            </div>
            {scenario.pickedWithDeal > 0 && (
              <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                {t("tabs.scenario.withDealNote", { count: scenario.pickedWithDeal, unit })}
              </p>
            )}

            {paretoLines.length > 0 && (
              <Card className="relative mt-4">
                <CardContent className="pt-6">
                  <LineChart
                    series={paretoLines}
                    scatterMarker={
                      scenario.pickedCount > 0
                        ? {
                            x: Math.min(scenario.pickedCount, PARETO_MAX),
                            y: scenario.pickedNeedsShare * 100,
                            label: t("tabs.scenario.paretoPicked", {
                              count: scenario.pickedCount,
                              share: pct(scenario.pickedNeedsShare),
                              unit,
                            }),
                          }
                        : undefined
                    }
                    xTickStep={10}
                    yLabel="%"
                    formatValue={(value) => `${value.toFixed(1).replace(/\.0$/, "")}%`}
                    ariaLabel={t("tabs.scenario.paretoAria")}
                  />
                  {scenario.pickedCount > 0 && (
                    <p className="mt-2 text-xs font-medium text-[var(--foreground)]">
                      {t("tabs.scenario.paretoPicked", {
                        count: scenario.pickedCount,
                        share: pct(scenario.pickedNeedsShare),
                        unit,
                      })}
                    </p>
                  )}
                  <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                    {t("tabs.scenario.paretoCaption", {
                      unit: unitLabels[params.unit],
                      max: PARETO_MAX,
                      publishers: scenario.publishers,
                    })}{" "}
                    {t("shared.needDefsPrefix")}{" "}
                    {t(`shared.needDefs.${needsDefKey(params.filters.need)}`)}
                  </p>
                </CardContent>
              </Card>
            )}
          </>
        )}
      </section>
    </div>
  );
}

export default ScenarioTab;
