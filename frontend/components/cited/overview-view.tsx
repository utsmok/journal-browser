"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import { LineChart } from "@/components/charts/line-chart";
import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import {
  CitedEmpty,
  CitedError,
  CITED_OA_GROUPS,
  needGroups,
  OaBar,
  pct,
  READ_SPLIT_COLORS,
  useCitedOaLabels,
  useCitedReadLabels,
} from "@/components/cited/shared";
import { oaStackSeries } from "@/components/cited/oa-series";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Card, CardContent } from "@/components/ui/card";
import { useCitedOaTrend } from "@/hooks/use-api";
import { useSiteMeta } from "@/hooks/use-site-meta";
import type { CitedSummaryResponse } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { formatInt } from "@/lib/format";

type CitedAccessKind = components["schemas"]["CitedAccessKind"];

/** One headline number of the needs-access base. */
function AccessCard({
  label,
  value,
  sub,
  children,
}: {
  label: string;
  value: string;
  sub?: string;
  children?: React.ReactNode;
}) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-xs font-medium text-[var(--muted-foreground)]">{label}</p>
        <p className="mt-1 text-2xl font-bold tabular-nums">{value}</p>
        {sub && <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">{sub}</p>}
        {children}
      </CardContent>
    </Card>
  );
}

/** Inline stacked bar of covered against uncovered needs access;
 * flexGrow splits the segments exactly proportionally, zero parts drop
 * out. */
function ReadBar({ parts }: { parts: { key: "covered" | "uncovered"; value: number }[] }) {
  const labels = useCitedReadLabels();
  const total = parts.reduce((n, p) => n + p.value, 0);
  if (total <= 0) return null;
  return (
    <div
      role="img"
      aria-label={parts.map((p) => `${labels[p.key]} ${formatInt(p.value)}`).join(", ")}
      className="flex h-2.5 w-full overflow-hidden rounded-full"
    >
      {parts.map(
        (p) =>
          p.value > 0 && (
            <div
              key={p.key}
              style={{ backgroundColor: READ_SPLIT_COLORS[p.key], flexGrow: p.value }}
              title={`${labels[p.key]}: ${formatInt(p.value)}`}
            />
          ),
      )}
    </div>
  );
}

function splitNeeds(rows: CitedAccessKind[], kind: CitedAccessKind["kind"]): CitedAccessKind {
  return (
    rows.find((row) => row.kind === kind) ?? {
      kind,
      references: 0,
      needs_access: 0,
      read_covered: 0,
      uncovered: 0,
    }
  );
}

const sum = (
  rows: CitedAccessKind[],
  key: "references" | "needs_access" | "read_covered" | "uncovered",
) => rows.reduce((n, row) => n + (row[key] ?? 0), 0);

/** Overview view: how much of the closed literature our researchers cite
 * the read agreements cover, and what the uncovered part is made of.
 * The windowed summary comes from the page (one request for the header,
 * the facets and this view); the per-year chart requests the open-access
 * trend with the citing window cleared, so it shows every harvested
 * year. */
export function OverviewView({
  params,
  update,
  summary,
  completeMax,
}: {
  params: CitedParams;
  update: UpdateCitedParams;
  summary: CitedSummaryResponse | undefined;
  /** The last complete citing year; the chart's tail turns dashed above
   * it. */
  completeMax: number;
}) {
  const t = useTranslations("cited");
  const site = useSiteMeta();
  const oaLabels = useCitedOaLabels();
  const readLabels = useCitedReadLabels();

  // All harvested years, independent of the citing window above.
  const allYears = useCitedOaTrend(
    React.useMemo(() => ({ ...params.filters, cy: undefined }), [params.filters]),
    "citing",
    "institute",
  );

  const access = summary?.access ?? [];
  const needs = sum(access, "needs_access");
  const covered = sum(access, "read_covered");
  const uncovered = sum(access, "uncovered");
  const references = sum(access, "references");
  const serial = splitNeeds(access, "serial");
  const book = splitNeeds(access, "book");
  const notAttributable =
    splitNeeds(access, "repository").uncovered + splitNeeds(access, "unknown").uncovered;

  const totals = summary?.totals;
  const openGroups = CITED_OA_GROUPS.filter(
    (group) => group !== "unknown" && !needGroups(params.filters.need).includes(group),
  );
  const openRefs = totals ? openGroups.reduce((n, group) => n + (totals.oa[group] ?? 0), 0) : 0;

  const yearly = React.useMemo(
    () =>
      oaStackSeries(allYears.data?.series ?? [], {
        labels: oaLabels,
        readLabels,
        need: params.filters.need,
        mode: "share",
      }),
    [allYears.data?.series, oaLabels, readLabels, params.filters.need],
  );
  const trendYears = allYears.data?.years ?? [];
  const dashedTail = (trendYears.at(-1) ?? 0) > completeMax;

  const allYearsRange =
    allYears.data?.years != null && allYears.data.years.length > 0
      ? `${allYears.data.years[0]}–${allYears.data.years.at(-1)}`
      : "—";

  const unitFilterActive = Boolean(params.filters.level && (params.filters.units?.length ?? 0) > 0);

  return (
    <section aria-labelledby="cited-overview-title" className="mt-4">
      <h2 id="cited-overview-title" className="max-w-prose text-lg font-semibold">
        {t("tabs.overview.question")}
      </h2>

      {summary == null ? (
        <Card className="relative overflow-hidden mt-4">
          <LoadingBar active />
          <CardContent className="pt-5">
            <ListSkeletonRows rows={6} />
          </CardContent>
        </Card>
      ) : needs === 0 && references === 0 ? (
        <CitedEmpty
          message={t("tabs.overview.empty")}
          hasFilters={hasActiveCitedFilters(params)}
          onClear={() => update({ filters: {} })}
        />
      ) : (
        <>
          <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <AccessCard
              label={t("tabs.overview.cards.open")}
              value={formatInt(openRefs)}
              sub={
                references > 0
                  ? t("tabs.overview.cards.openSub", { share: pct(openRefs / references) })
                  : undefined
              }
            />
            <AccessCard
              label={t("tabs.overview.cards.needs")}
              value={formatInt(needs)}
              sub={
                references > 0
                  ? t("tabs.overview.cards.needsSub", { share: pct(needs / references) })
                  : undefined
              }
            />
            <AccessCard
              label={t("tabs.overview.cards.covered")}
              value={formatInt(covered)}
              sub={
                references > 0
                  ? t("tabs.overview.cards.coveredSubAll", {
                      share: pct(covered / references),
                    })
                  : undefined
              }
            />
            <AccessCard label={t("tabs.overview.cards.uncovered")} value={formatInt(uncovered)}>
              {uncovered > 0 && (
                <dl className="mt-2 space-y-0.5 text-xs text-[var(--muted-foreground)]">
                  <div className="flex justify-between gap-2">
                    <dt>{t("tabs.overview.kinds.serial")}</dt>
                    <dd className="tabular-nums">{formatInt(serial.uncovered)}</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt>{t("tabs.overview.kinds.book")}</dt>
                    <dd className="tabular-nums">{formatInt(book.uncovered)}</dd>
                  </div>
                  <div className="flex justify-between gap-2">
                    <dt>{t("tabs.overview.kinds.notAttributable")}</dt>
                    <dd className="tabular-nums">{formatInt(notAttributable)}</dd>
                  </div>
                </dl>
              )}
            </AccessCard>
          </div>

          {totals && (
            <Card className="mt-4">
              <CardContent className="pt-6">
                <h3 className="text-sm font-semibold">{t("tabs.overview.allRefsTitle")}</h3>
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                  {t("tabs.overview.allRefsCaption")}
                </p>
                <div className="mt-3">
                  <OaBar
                    split={totals.oa}
                    labels={oaLabels}
                    need={params.filters.need}
                    readLabels={readLabels}
                    needs={{
                      covered: totals.needs_access_covered,
                      uncovered: totals.needs_access_uncovered,
                    }}
                    className="h-3.5"
                  />
                </div>
              </CardContent>
            </Card>
          )}

          {needs > 0 && (
            <Card className="mt-4">
              <CardContent className="pt-6">
                <h3 className="text-sm font-semibold">{t("tabs.overview.barsTitle")}</h3>
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                  {t("tabs.overview.barsCaption")}
                </p>
                <ul className="mt-3 space-y-2.5">
                  {access
                    .filter((row) => row.needs_access > 0)
                    .map((row) => (
                      <li
                        key={row.kind}
                        className="flex flex-col gap-1 sm:flex-row sm:items-center sm:gap-3"
                      >
                        <span className="truncate text-sm sm:w-44 sm:shrink-0">
                          {t(`tabs.overview.kinds.${row.kind}`)}
                        </span>
                        <ReadBar
                          parts={[
                            { key: "covered", value: row.read_covered },
                            { key: "uncovered", value: row.uncovered },
                          ]}
                        />
                        <span className="text-xs tabular-nums text-[var(--muted-foreground)] sm:w-44 sm:shrink-0 sm:text-right">
                          {t("tabs.overview.barsShare", {
                            covered: formatInt(row.read_covered),
                            uncovered: formatInt(row.uncovered),
                            share: pct(row.read_covered / row.needs_access),
                          })}
                        </span>
                      </li>
                    ))}
                </ul>
              </CardContent>
            </Card>
          )}

          <Card className="relative mt-4">
            <LoadingBar active={allYears.isFetching && !allYears.isPending} />
            <CardContent className="pt-6">
              <h3 className="text-sm font-semibold">{t("tabs.overview.yearsTitle")}</h3>
              {allYears.isPending ? (
                <div className="mt-3">
                  <ListSkeletonRows rows={3} />
                </div>
              ) : allYears.isError ? (
                <div className="mt-3">
                  <CitedError error={allYears.error} retry={() => allYears.refetch()} />
                </div>
              ) : yearly.length > 0 ? (
                <>
                  <div className="mt-3">
                    <LineChart
                      series={yearly}
                      stacked
                      partialLastX={dashedTail}
                      yHeadroom
                      yLabel="%"
                      formatValue={pct}
                      ariaLabel={t("tabs.overview.yearsAria")}
                    />
                  </div>
                  <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                    {t(
                      dashedTail
                        ? "tabs.overview.yearsCaption"
                        : "tabs.overview.yearsCaptionComplete",
                      { range: allYearsRange },
                    )}
                  </p>
                </>
              ) : null}
            </CardContent>
          </Card>

          {summary.coverage && (
            <Card className="mt-4">
              <CardContent className="pt-6">
                <h3 className="text-sm font-semibold">{t("tabs.overview.qualityTitle")}</h3>
                <ul className="mt-2 space-y-1.5 text-sm text-[var(--muted-foreground)]">
                  <li>
                    {t("tabs.overview.qualityCoverage", {
                      count: formatInt(summary.coverage.citing_works_with_refs),
                      inst: site.short || site.name,
                    })}
                  </li>
                  {unitFilterActive && summary.unit_coverage != null && (
                    <li>
                      {t("tabs.overview.qualityUnits", { share: pct(summary.unit_coverage) })}
                    </li>
                  )}
                  <li>{t("tabs.overview.qualityRegister")}</li>
                </ul>
              </CardContent>
            </Card>
          )}
        </>
      )}
    </section>
  );
}

export default OverviewView;
