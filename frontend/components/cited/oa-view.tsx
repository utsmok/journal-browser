"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import * as React from "react";

import { LineChart, type LineSeries } from "@/components/charts/line-chart";
import { Sparkline } from "@/components/charts/sparkline";
import {
  hasActiveCitedFilters,
  writeCitedParams,
  type CitedOaAxis,
  type CitedOaRows,
  type CitedParams,
  type UpdateCitedParams,
} from "@/components/cited/cited-params";
import {
  CitedEmpty,
  CitedError,
  fmtGrowthPp,
  pct,
  selectClass,
  SwitchGroup,
  useCitedOaLabels,
  useCitedReadLabels,
} from "@/components/cited/shared";
import { oaStackSeries } from "@/components/cited/oa-series";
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
import { useInstitution } from "@/hooks/use-institution";
import type { CitedOaTrendPoint, CitedOaTrendRow } from "@/lib/api";
import { formatInt } from "@/lib/format";

const ROW_LEVELS: readonly CitedOaRows[] = [
  "faculty",
  "group",
  "institute",
  "publisher",
  "agreement",
];

/** The last complete citing year: every headline number reads a year at
 * or below the cutoff (the last complete year, or the year before the
 * current one before the summary has answered). */
function lastCompleteYear(
  points: CitedOaTrendPoint[],
  cutoff: number,
): CitedOaTrendPoint | undefined {
  return [...points].reverse().find((p) => p.year <= cutoff);
}

/** Change between the last and first complete year, as a fraction for
 * fmtGrowthPp. */
function change(first: number | null, last: number | null): number | null {
  return first == null || last == null ? null : last - first;
}

/** Open access view: how much of what researchers cite is open now, and
 * how much reading depends on a read agreement, per year and per row. */
export function OaView({
  params,
  update,
  completeMax,
}: {
  params: CitedParams;
  update: UpdateCitedParams;
  /** The last complete citing year; the cards read it instead of the
   * calendar. */
  completeMax?: number;
}) {
  const t = useTranslations("cited");
  const inst = useInstitution();
  const oaLabels = useCitedOaLabels();
  const readLabels = useCitedReadLabels();
  const mode = params.oaMode ?? "share";
  const axis = params.oaAxis ?? "citing";
  const rowsLevel = params.oaRows ?? "faculty";
  const oa = useCitedOaTrend(params.filters, axis, rowsLevel);
  const points = oa.data?.series ?? [];
  const years = oa.data?.years ?? [];
  const cutoff = completeMax ?? new Date().getFullYear() - 1;
  const last = lastCompleteYear(points, cutoff);
  const first = [...points].find((p) => p.year <= cutoff);
  const openShare =
    last && last.known > 0
      ? (last.known - last.needs_read - last.needs_uncovered) / last.known
      : null;
  const reliance = last && last.known > 0 ? last.needs_read / last.known : null;
  const relianceChange =
    first && first.known > 0 && last && last.known > 0
      ? change(first.needs_read / first.known, last.needs_read / last.known)
      : null;

  // 100% stacked area (share mode) or raw counts (count mode): the open
  // groups plus the two needs-access parts, unknown included in count
  // mode only.
  const stackLines: LineSeries[] = oaStackSeries(points, {
    labels: oaLabels,
    readLabels,
    need: params.filters.need,
    mode,
    unknownLabel: t("shared.oa.unknown"),
  });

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
        <SwitchGroup
          label={t("tabs.openaccess.modeLabel")}
          value={mode}
          options={[
            { value: "share", label: t("tabs.openaccess.modeShare") },
            { value: "count", label: t("tabs.openaccess.modeCount") },
          ]}
          onChange={(next) => update({ oaMode: next === "count" ? "count" : undefined })}
        />
        {axis === "published" && (
          <Link
            href={`/${inst}/cited?${writeCitedParams({ ...params, tab: "explore", view: "age" })}`}
            className="text-xs text-[var(--primary-text)] underline-offset-2 hover:underline"
          >
            {t("tabs.openaccess.agePointer")}
          </Link>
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
                  partialLastX={(years.at(-1) ?? 0) > cutoff}
                  height={240}
                  yLabel={mode === "count" ? t("tabs.openaccess.yReferences") : "%"}
                  formatValue={mode === "count" ? formatInt : pct}
                  ariaLabel={t(
                    mode === "count"
                      ? "tabs.openaccess.chartAriaCount"
                      : "tabs.openaccess.chartAria",
                  )}
                />
              </div>
              <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                {t(
                  mode === "count"
                    ? "tabs.openaccess.chartCaptionCount"
                    : "tabs.openaccess.chartCaption",
                )}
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
                    <TableHead hint={t("tabs.openaccess.rowsNameHint")}>
                      {t("tabs.openaccess.rowsName")}
                    </TableHead>
                    <TableHead
                      className="text-right"
                      hint={t("tabs.openaccess.rowsReferencesHint")}
                    >
                      {t("tabs.openaccess.rowsReferences")}
                    </TableHead>
                    <TableHead hint={t("tabs.openaccess.rowsOpenHint")}>
                      {t("tabs.openaccess.rowsOpen")}
                    </TableHead>
                    <TableHead hint={t("tabs.openaccess.rowsRelianceHint")}>
                      {t("tabs.openaccess.rowsReliance")}
                    </TableHead>
                    <TableHead
                      className="text-right"
                      hint={t("tabs.openaccess.rowsOpenChangeHint")}
                    >
                      {t("tabs.openaccess.rowsOpenChange")}
                    </TableHead>
                    <TableHead
                      className="text-right"
                      hint={t("tabs.openaccess.rowsRelianceChangeHint")}
                    >
                      {t("tabs.openaccess.rowsRelianceChange")}
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(oa.data?.rows ?? []).map((row) => {
                    const clickable = rowsLevel !== "agreement" && row.key !== "none";
                    return (
                      <TableRow key={row.key}>
                        <TableCell className="max-w-56">
                          {clickable ? (
                            <button
                              type="button"
                              onClick={() => rowClick(row)}
                              className="block w-full truncate text-left font-medium text-[var(--foreground)] underline-offset-2 hover:text-[var(--primary-text)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                            >
                              {row.name ?? row.key}
                            </button>
                          ) : (
                            <span className="block truncate">{row.name ?? row.key}</span>
                          )}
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
                          {fmtGrowthPp(
                            change(row.reliance_first ?? null, row.reliance_last ?? null),
                          )}
                        </TableCell>
                      </TableRow>
                    );
                  })}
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
