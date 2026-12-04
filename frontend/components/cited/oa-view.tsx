"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import { LineChart, type LineSeries } from "@/components/charts/line-chart";
import { Sparkline } from "@/components/charts/sparkline";
import type {
  CitedOaAxis,
  CitedOaRows,
  CitedParams,
  UpdateCitedParams,
} from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import {
  CITED_OA_GROUPS,
  CitedEmpty,
  CitedError,
  citedOaColor,
  fmtGrowthPp,
  needGroups,
  pct,
  READ_SPLIT_COLORS,
  selectClass,
  useCitedOaLabels,
  type CitedOaGroup,
} from "@/components/cited/shared";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Card, CardContent } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useCitedOaTrend } from "@/hooks/use-api";
import type { CitedOaTrendPoint, CitedOaTrendRow } from "@/lib/api";
import { formatInt } from "@/lib/format";

const ROW_LEVELS: readonly CitedOaRows[] = [
  "faculty",
  "group",
  "institute",
  "publisher",
  "agreement",
];

/** The last complete citing year: the current year is still arriving, so
 * every headline number reads the year before it. */
function lastCompleteYear(points: CitedOaTrendPoint[]): CitedOaTrendPoint | undefined {
  const current = new Date().getFullYear();
  return [...points].reverse().find((p) => p.year < current);
}

/** Change between the last and first complete year, as a fraction for
 * fmtGrowthPp. */
function change(first: number | null, last: number | null): number | null {
  return first == null || last == null ? null : last - first;
}

/** Open access view: how much of what researchers cite is open now, and
 * how much reading depends on a read agreement, per year and per row. */
export function OaView({ params, update }: { params: CitedParams; update: UpdateCitedParams }) {
  const t = useTranslations("cited");
  const oaLabels = useCitedOaLabels();
  const axis = params.oaAxis ?? "citing";
  const rowsLevel = params.oaRows ?? "faculty";
  const oa = useCitedOaTrend(params.filters, axis, rowsLevel);
  const points = oa.data?.series ?? [];
  const years = oa.data?.years ?? [];
  const last = lastCompleteYear(points);
  const first = [...points].find((p) => p.year < new Date().getFullYear());
  const openShare = last
    ? (last.known - last.needs_read - last.needs_uncovered) / last.known
    : null;
  const reliance = last ? last.needs_read / last.known : null;
  const relianceChange =
    first && last ? change(first.needs_read / first.known, last.needs_read / last.known) : null;

  // 100% stacked area: the open groups (those the need switch does not
  // count as needing access, unknown left out) plus the two needs-access
  // parts, which replace the groups they cover; shares of the known
  // references per year, so the layers sum to 100%.
  const needs = needGroups(params.filters.need);
  const knownOf = (p: CitedOaTrendPoint) => p.known || null;
  const stackLines: LineSeries[] = [
    ...CITED_OA_GROUPS.filter((g) => g !== "unknown" && !needs.includes(g)).map(
      (group: CitedOaGroup) => ({
        id: group,
        label: oaLabels[group],
        color: citedOaColor(group),
        points: points.map((p) => {
          const known = knownOf(p);
          return { x: p.year, y: known == null ? null : p.oa[group] / known };
        }),
      }),
    ),
    {
      id: "needs_read",
      label: t("tabs.openaccess.stackedNeedsRead"),
      color: READ_SPLIT_COLORS.covered,
      points: points.map((p) => {
        const known = knownOf(p);
        return { x: p.year, y: known == null ? null : p.needs_read / known };
      }),
    },
    {
      id: "needs_uncovered",
      label: t("tabs.openaccess.stackedNeedsUncovered"),
      color: READ_SPLIT_COLORS.uncovered,
      points: points.map((p) => {
        const known = knownOf(p);
        return { x: p.year, y: known == null ? null : p.needs_uncovered / known };
      }),
    },
  ].filter((line) => line.points.some((p) => p.y != null && p.y > 0));

  const rowClick = (row: CitedOaTrendRow) => {
    if (row.key === "none") return;
    if (rowsLevel === "publisher") {
      update({ filters: { ...params.filters, pub: [row.key] } });
    } else if (rowsLevel !== "agreement") {
      update({
        filters: { ...params.filters, level: rowsLevel, units: [row.key] },
      });
    }
  };

  return (
    <div>
      <h2 className="max-w-prose text-lg font-semibold">{t("tabs.openaccess.question")}</h2>
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1">
        <label className="flex items-center gap-2 text-xs text-[var(--muted-foreground)]">
          {t("tabs.openaccess.axisLabel")}
          <select
            aria-label={t("tabs.openaccess.axisLabel")}
            className={selectClass}
            value={axis}
            onChange={(e) => update({ oaAxis: e.target.value as CitedOaAxis })}
          >
            <option value="citing">{t("tabs.openaccess.axisCiting")}</option>
            <option value="published">{t("tabs.openaccess.axisPublished")}</option>
          </select>
        </label>
        {axis === "published" && (oa.data?.earlier ?? 0) > 0 && (
          <span className="text-xs text-[var(--muted-foreground)]">
            {t("tabs.openaccess.earlier", { count: formatInt(oa.data?.earlier ?? 0) })}
          </span>
        )}
      </div>

      {oa.isError ? (
        <div className="mt-4">
          <CitedError error={oa.error} retry={() => void oa.refetch()} />
        </div>
      ) : years.length === 0 && !oa.isPending ? (
        <div className="mt-4">
          <CitedEmpty
            message={t("tabs.openaccess.empty")}
            hasFilters={hasActiveCitedFilters(params)}
            onClear={() => update({ filters: {} })}
          />
        </div>
      ) : (
        <>
          <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            <Card>
              <CardContent className="p-4">
                <p className="text-xs font-medium text-[var(--muted-foreground)]">
                  {t("tabs.openaccess.cards.open")}
                </p>
                <p className="mt-1 text-2xl font-bold tabular-nums">
                  {last ? pct(openShare) : "—"}
                </p>
                {last && (
                  <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                    {t("tabs.openaccess.cards.yearSub", { year: last.year })}
                  </p>
                )}
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <p className="text-xs font-medium text-[var(--muted-foreground)]">
                  {t("tabs.openaccess.cards.reliance")}
                </p>
                <p className="mt-1 text-2xl font-bold tabular-nums">{last ? pct(reliance) : "—"}</p>
                {last && (
                  <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                    {t("tabs.openaccess.cards.yearSub", { year: last.year })}
                  </p>
                )}
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <p className="text-xs font-medium text-[var(--muted-foreground)]">
                  {t("tabs.openaccess.cards.relianceChange")}
                </p>
                <p className="mt-1 text-2xl font-bold tabular-nums">
                  {fmtGrowthPp(relianceChange)}
                </p>
                {first && last && (
                  <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                    {t("tabs.openaccess.cards.changeSub", {
                      first: String(first.year),
                      last: String(last.year),
                    })}
                  </p>
                )}
              </CardContent>
            </Card>
          </div>

          <Card className="relative mt-4">
            <LoadingBar active={oa.isFetching && !oa.isPending} />
            <CardContent className="pt-6">
              <h3 className="text-base font-semibold">{t("tabs.openaccess.chartTitle")}</h3>
              <div className="mt-3">
                <LineChart
                  series={stackLines}
                  stacked
                  height={240}
                  yLabel="%"
                  formatValue={pct}
                  ariaLabel={t("tabs.openaccess.chartAria")}
                />
              </div>
              <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                {t("tabs.openaccess.chartCaption")}
              </p>
            </CardContent>
          </Card>

          <section aria-labelledby="cited-oa-rows-title" className="mt-6">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h3 id="cited-oa-rows-title" className="text-base font-semibold">
                {t("tabs.openaccess.rowsTitle")}
              </h3>
              <label className="flex items-center gap-2 text-xs text-[var(--muted-foreground)]">
                {t("tabs.openaccess.rowsLevelLabel")}
                <select
                  aria-label={t("tabs.openaccess.rowsLevelLabel")}
                  className={selectClass}
                  value={rowsLevel}
                  onChange={(e) => update({ oaRows: e.target.value as CitedOaRows })}
                >
                  {ROW_LEVELS.map((level) => (
                    <option key={level} value={level}>
                      {t(`tabs.openaccess.rowsLevel.${level}`)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            {oa.isPending ? (
              <div className="mt-3">
                <ListSkeletonRows rows={6} />
              </div>
            ) : (
              <Table className="mt-2">
                <TableHeader>
                  <TableRow>
                    <TableHead>{t("tabs.openaccess.rowsName")}</TableHead>
                    <TableHead className="text-right">
                      {t("tabs.openaccess.rowsReferences")}
                    </TableHead>
                    <TableHead>{t("tabs.openaccess.rowsOpen")}</TableHead>
                    <TableHead>{t("tabs.openaccess.rowsReliance")}</TableHead>
                    <TableHead className="text-right">
                      {t("tabs.openaccess.rowsOpenChange")}
                    </TableHead>
                    <TableHead className="text-right">
                      {t("tabs.openaccess.rowsRelianceChange")}
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(oa.data?.rows ?? []).map((row) => (
                    <TableRow
                      key={row.key}
                      onClick={() => rowClick(row)}
                      className={
                        rowsLevel === "agreement" || row.key === "none"
                          ? undefined
                          : "cursor-pointer"
                      }
                    >
                      <TableCell className="max-w-56">
                        <span className="block truncate">{row.name ?? row.key}</span>
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatInt(row.references)}
                      </TableCell>
                      <TableCell>
                        <Sparkline
                          values={row.open_share}
                          ariaLabel={t("tabs.openaccess.openAria", {
                            name: row.name ?? row.key,
                          })}
                        />
                      </TableCell>
                      <TableCell>
                        <Sparkline
                          values={row.reliance}
                          ariaLabel={t("tabs.openaccess.relianceAria", {
                            name: row.name ?? row.key,
                          })}
                        />
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtGrowthPp(change(row.open_first ?? null, row.open_last ?? null))}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {fmtGrowthPp(change(row.reliance_first ?? null, row.reliance_last ?? null))}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
            <p className="mt-2 text-xs text-[var(--muted-foreground)]">
              {t("tabs.openaccess.rowsCaption")}
            </p>
          </section>

          <p className="mt-4 max-w-prose text-xs text-[var(--muted-foreground)]">
            {t("tabs.openaccess.note")}
          </p>
        </>
      )}
    </div>
  );
}

export default OaView;
