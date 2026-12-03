"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import {
  CITED_OA_GROUPS,
  CitedEmpty,
  CitedError,
  citedOaColor,
  fmtOne,
  needsDefKey,
  pct,
  publisherRowLabel,
  selectClass,
  useCitedOaLabels,
  useCitedUnitLabels,
} from "@/components/cited/shared";
import { LineChart, type LineSeries } from "@/components/charts/line-chart";
import { Histogram, type HistogramBar } from "@/components/charts/histogram";
import { GapCsvButton } from "@/components/gap-csv-button";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Card, CardContent } from "@/components/ui/card";
import { useCitedTrend } from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import { useSiteMeta } from "@/hooks/use-site-meta";
import { citedCsvHref } from "@/lib/api";
import { formatInt } from "@/lib/format";

const MEASURES = ["references", "share", "per1000", "needs", "needs_share"] as const;
type TrendMeasure = (typeof MEASURES)[number];

/** Cycle for publisher lines, drawn from the theme palettes. */
const SERIES_COLORS = [
  "var(--primary)",
  "var(--oa-gold)",
  "var(--oa-hybrid)",
  "var(--oa-diamond)",
  "var(--oa-bronze)",
  "var(--oa-green)",
  "var(--org-education)",
  "var(--org-facility)",
  "var(--org-healthcare)",
  "var(--org-company)",
  "var(--org-government)",
  "var(--org-nonprofit)",
];

/** Dot legend matching the OaCompositionLegend style. */
function ChartLegend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--muted-foreground)]">
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-1.5">
          <span
            aria-hidden
            className="inline-block size-2.5 shrink-0 rounded-full"
            style={{ backgroundColor: item.color }}
          />
          {item.label}
        </li>
      ))}
    </ul>
  );
}

/** Trends tab: the selected measure per citing year, one line per
 * publisher, plus the OA share of all references per year. Controls live
 * in the URL (`series`, `measure`, `smooth`, `split`, `other`). */
export function TrendTab({ params, update }: { params: CitedParams; update: UpdateCitedParams }) {
  const t = useTranslations("cited");
  const inst = useInstitution();
  const site = useSiteMeta();
  const unitLabels = useCitedUnitLabels();
  const oaLabels = useCitedOaLabels();

  const seriesValue = params.series ?? "top:10";
  const rawMeasure = params.measure ?? "references";
  const measure: TrendMeasure = (MEASURES as readonly string[]).includes(rawMeasure)
    ? (rawMeasure as TrendMeasure)
    : "references";
  const smoothValue = params.smooth ?? 0;
  const seriesIsPicked = !seriesValue.startsWith("top:");
  const showPickedOption = params.pick.length > 0 || seriesIsPicked;

  const trend = useCitedTrend(
    params.filters,
    params.unit,
    seriesValue,
    measure,
    smoothValue,
    params.split,
    params.other,
  );

  const years = trend.data?.years ?? [];
  const lines: LineSeries[] = (trend.data?.series ?? []).map((s, i) => ({
    id: s.id ?? `series-${i}`,
    label: publisherRowLabel(s.id, s.name, t),
    color: SERIES_COLORS[i % SERIES_COLORS.length],
    points: years.map((year, k) => ({ x: year, y: s.values[k] ?? null })),
  }));
  const other = trend.data?.other;
  if (other) {
    lines.push({
      id: "other",
      label: t("tabs.trend.otherSeries"),
      // Muted grey keeps the extra line apart from the publisher palette.
      color: "var(--muted-foreground)",
      points: years.map((year, k) => ({ x: year, y: other.values[k] ?? null })),
    });
  }
  // UT works of the current year are still arriving in Pure, so the last
  // point of a line into this year is incomplete.
  const partialLastX = years.at(-1) === new Date().getFullYear();

  const oaShare = trend.data?.oa_share;
  const oaLines: LineSeries[] = oaShare
    ? CITED_OA_GROUPS.map((group) => ({ group, values: oaShare.parts[group] ?? [] }))
        .filter(({ values }) => values.some((v) => v > 0))
        .map(({ group, values }) => ({
          id: group,
          label: oaLabels[group],
          color: citedOaColor(group),
          points: oaShare.years.map((year, k) => ({ x: year, y: values[k] ?? null })),
        }))
    : [];

  // trend.csv takes the same series, measure and smoothing as the chart,
  // appended to the filter query the CSV builder makes.
  const base = citedCsvHref(inst, "trend.csv", params.filters, params.unit);
  const joiner = base.includes("?") ? "&" : "?";
  const trendCsvHref =
    base +
    joiner +
    `series=${encodeURIComponent(seriesValue)}` +
    `&measure=${measure}` +
    (smoothValue ? `&smooth=${smoothValue}` : "") +
    (params.split ? `&split=${encodeURIComponent(params.split)}` : "") +
    (params.other ? "&other=1" : "");

  // With a split publisher picked, the backend answers with its per-year
  // OA counts in `split`; one stacked bar per year, drawer style.
  const splitData = trend.data?.split;
  const splitBars: HistogramBar[] = splitData
    ? splitData.years.map((year, k) => ({
        label: String(year),
        parts: CITED_OA_GROUPS.map((group) => ({
          id: group,
          label: oaLabels[group],
          color: citedOaColor(group),
          value: splitData.parts[group]?.[k] ?? 0,
        })),
      }))
    : [];
  const splitSeries = trend.data?.series.find((s) => s.id === params.split);
  const splitName = publisherRowLabel(params.split, splitSeries?.name, t);
  const splitLegend = splitData
    ? CITED_OA_GROUPS.filter((group) => (splitData.parts[group] ?? []).some((v) => v > 0)).map(
        (group) => ({ label: oaLabels[group], color: citedOaColor(group) }),
      )
    : [];

  const needsInMeasure = measure === "needs" || measure === "needs_share";

  return (
    <div>
      <section aria-labelledby="cited-trend-title">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="cited-trend-title" className="text-base font-semibold">
            {t("tabs.trend.title")}
          </h2>
          <GapCsvButton href={trendCsvHref} />
        </div>
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("tabs.trend.csvNote")}</p>

        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
          <div className="flex min-w-0 items-center gap-1.5">
            <label htmlFor="cited-trend-series" className="text-[var(--muted-foreground)]">
              {t("tabs.trend.seriesLabel")}
            </label>
            <select
              id="cited-trend-series"
              className={selectClass}
              value={seriesIsPicked ? "picked" : seriesValue}
              onChange={(e) => {
                const v = e.target.value;
                update({
                  series:
                    v === "top:10"
                      ? undefined
                      : v === "picked"
                        ? params.pick.join("|") || undefined
                        : v,
                });
              }}
            >
              <option value="top:5">{t("tabs.trend.seriesTop", { count: 5 })}</option>
              <option value="top:10">{t("tabs.trend.seriesTop", { count: 10 })}</option>
              <option value="top:20">{t("tabs.trend.seriesTop", { count: 20 })}</option>
              {showPickedOption && (
                <option value="picked">
                  {t("tabs.trend.seriesPicked", { count: params.pick.length })}
                </option>
              )}
            </select>
          </div>

          <div className="flex min-w-0 items-center gap-1.5">
            <label htmlFor="cited-trend-measure" className="text-[var(--muted-foreground)]">
              {t("tabs.trend.measureLabel")}
            </label>
            <select
              id="cited-trend-measure"
              className={selectClass}
              value={measure}
              onChange={(e) =>
                update({ measure: e.target.value === "references" ? undefined : e.target.value })
              }
            >
              {MEASURES.map((m) => (
                <option key={m} value={m}>
                  {t(`tabs.trend.measures.${m}`)}
                </option>
              ))}
            </select>
          </div>

          <div className="flex min-w-0 items-center gap-1.5">
            <label htmlFor="cited-trend-smooth" className="text-[var(--muted-foreground)]">
              {t("tabs.trend.smoothLabel")}
            </label>
            <select
              id="cited-trend-smooth"
              className={selectClass}
              value={String(smoothValue)}
              onChange={(e) => {
                const v = Number.parseInt(e.target.value, 10);
                update({ smooth: v === 1 || v === 2 || v === 3 ? v : undefined });
              }}
            >
              <option value="0">{t("tabs.trend.smoothNone")}</option>
              <option value="1">{t("tabs.trend.smoothThree")}</option>
              <option value="2">{t("tabs.trend.smoothFive")}</option>
              <option value="3">{t("tabs.trend.smoothSeven")}</option>
            </select>
          </div>

          <div className="flex min-w-0 items-center gap-1.5">
            <label htmlFor="cited-trend-split" className="text-[var(--muted-foreground)]">
              {t("tabs.trend.splitLabel")}
            </label>
            <select
              id="cited-trend-split"
              className={selectClass}
              value={params.split ?? "off"}
              onChange={(e) =>
                update({ split: e.target.value === "off" ? undefined : e.target.value })
              }
            >
              <option value="off">{t("tabs.trend.splitNone")}</option>
              {(trend.data?.series ?? []).map((s) => (
                <option key={s.id ?? s.name} value={s.id ?? "none"}>
                  {publisherRowLabel(s.id, s.name, t)}
                </option>
              ))}
              {params.split && !trend.data?.series.some((s) => s.id === params.split) && (
                <option value={params.split}>
                  {publisherRowLabel(params.split, undefined, t)}
                </option>
              )}
            </select>
          </div>

          <label
            htmlFor="cited-trend-other"
            className="flex cursor-pointer items-center gap-1.5 text-[var(--foreground)]"
          >
            <input
              id="cited-trend-other"
              type="checkbox"
              checked={params.other ?? false}
              onChange={(e) => update({ other: e.target.checked || undefined })}
              className="size-3.5 accent-[var(--primary)]"
            />
            {t("tabs.trend.otherLabel")}
          </label>
        </div>

        <Card className="relative mt-3">
          <LoadingBar active={trend.isFetching && !trend.isPending} />
          <CardContent className="pt-6">
            {trend.isPending && <ListSkeletonRows rows={6} />}
            {trend.isError && <CitedError error={trend.error} retry={() => trend.refetch()} />}
            {trend.data && lines.length === 0 && !splitData && (
              <CitedEmpty
                message={t("tabs.trend.empty")}
                hasFilters={hasActiveCitedFilters(params)}
                onClear={() => update({ filters: {} })}
              />
            )}
            {trend.data && splitData && (
              <div className="border-b border-[var(--border)] pb-4">
                <h3 className="text-sm font-semibold">
                  {t("tabs.trend.splitTitle", { name: splitName })}
                </h3>
                <Histogram
                  bars={splitBars}
                  xName={t("tabs.trend.citingYear")}
                  formatValue={formatInt}
                  ariaLabel={t("tabs.trend.splitAria", { name: splitName })}
                />
                <ChartLegend items={splitLegend} />
              </div>
            )}
            {trend.data && lines.length > 0 && (
              <>
                <LineChart
                  series={lines}
                  partialLastX={partialLastX}
                  yLabel={unitLabels[params.unit]}
                  formatValue={(value) =>
                    measure === "share" || measure === "needs_share"
                      ? pct(value)
                      : measure === "per1000"
                        ? fmtOne(value)
                        : formatInt(value)
                  }
                  ariaLabel={t("tabs.trend.chartAria", { unit: unitLabels[params.unit] })}
                />
                <ChartLegend items={lines.map((l) => ({ label: l.label, color: l.color }))} />
                <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                  {t("tabs.trend.caption", { unit: unitLabels[params.unit] })}
                  {partialLastX &&
                    ` ${t("tabs.trend.partialNote", { inst: site.short || site.name })}`}
                  {needsInMeasure &&
                    ` ${t("shared.needDefsPrefix")} ${t(
                      `shared.needDefs.${needsDefKey(params.filters.need)}`,
                    )}`}
                </p>
              </>
            )}
          </CardContent>
        </Card>
      </section>

      {oaLines.length > 0 && (
        <section aria-labelledby="cited-trend-oa-title" className="mt-8">
          <h2 id="cited-trend-oa-title" className="text-base font-semibold">
            {t("tabs.trend.oaTitle")}
          </h2>
          <Card className="relative mt-3">
            <LoadingBar active={trend.isFetching && !trend.isPending} />
            <CardContent className="pt-6">
              <LineChart
                series={oaLines}
                stacked
                height={220}
                partialLastX={partialLastX}
                yLabel="%"
                formatValue={pct}
                ariaLabel={t("tabs.trend.oaChartAria")}
              />
              <ChartLegend items={oaLines.map((l) => ({ label: l.label, color: l.color }))} />
              <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                {t("tabs.trend.oaCaption")}
              </p>
            </CardContent>
          </Card>
        </section>
      )}
    </div>
  );
}

export default TrendTab;
