"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import { Histogram } from "@/components/charts/histogram";
import { Heatmap } from "@/components/charts/heatmap";
import { LineChart } from "@/components/charts/line-chart";
import { ageMixRows } from "@/components/cited/age-mix";
import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import {
  AGE_MIX_GROUPS,
  CitedEmpty,
  CitedError,
  citedAgeMixColor,
  fmtOne,
  needGroups,
  pct,
  publisherRowLabel,
  READ_SPLIT_COLORS,
  READ_SPLIT_KEYS,
  useCitedReadLabels,
  useCitedUnitLabels,
  needsDefKey,
} from "@/components/cited/shared";
import { GapCsvButton } from "@/components/gap-csv-button";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Card, CardContent } from "@/components/ui/card";
import { Hint } from "@/components/ui/hint";
import { SortHead } from "@/components/ui/sort-head";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useCitedAge } from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import { citedCsvHref } from "@/lib/api";
import { formatInt } from "@/lib/format";

/** One percentile fact of the overall stats. */
function StatCard({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-xs font-medium text-[var(--muted-foreground)]">
          <Hint content={hint}>{label}</Hint>
        </p>
        <p className="mt-1 text-xl font-bold tabular-nums">{value}</p>
      </CardContent>
    </Card>
  );
}

type AgeSortKey = "publisher" | "references" | "median" | "older" | "window";

/** Age tab: how old the cited works are. Two views of `age_years`: a
 * histogram split by OA group with a backfile threshold slider, and
 * per-publisher percentiles. The threshold lives in the URL
 * (`threshold`). */
export function AgeTab({ params, update }: { params: CitedParams; update: UpdateCitedParams }) {
  const t = useTranslations("cited");
  const inst = useInstitution();
  const unitLabels = useCitedUnitLabels();
  const readLabels = useCitedReadLabels();

  const urlThreshold = params.threshold ?? 10;
  const [localThreshold, setLocalThreshold] = React.useState(urlThreshold);
  React.useEffect(() => {
    setLocalThreshold(urlThreshold);
  }, [urlThreshold]);

  const debounceRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const handleThresholdChange = (v: number) => {
    setLocalThreshold(v);
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => {
      update({ threshold: v === 10 ? undefined : v });
    }, 300);
  };

  const [sortKey, setSortKey] = React.useState<AgeSortKey>("references");
  const [sortDir, setSortDir] = React.useState<"asc" | "desc">("desc");
  const toggleSort = (key: AgeSortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir(key === "publisher" ? "asc" : "desc");
    }
  };

  const age = useCitedAge(params.filters, params.unit, urlThreshold);

  const buckets = React.useMemo(() => age.data?.histogram ?? [], [age.data?.histogram]);
  const hasNegBucket = buckets.some((b) => b.max_age != null && b.max_age < 0);
  const bars = buckets.map((bucket) => {
    const read = bucket.read ?? { covered: 0, uncovered: 0, open: 0 };
    return {
      label: bucket.label,
      parts: READ_SPLIT_KEYS.map((key) => ({
        id: key,
        label: readLabels[key],
        color: READ_SPLIT_COLORS[key],
        value: read[key] ?? 0,
      })),
    };
  });
  // The first bucket beyond the threshold marks where "older than N" starts.
  const markerIndex = buckets.findIndex(
    (bucket) => bucket.max_age == null || bucket.max_age > localThreshold,
  );
  const marker =
    markerIndex >= 0
      ? { index: markerIndex, label: t("tabs.age.markerLabel", { count: localThreshold }) }
      : undefined;

  const activeNeedGroups = React.useMemo(
    () => needGroups(params.filters.need),
    [params.filters.need],
  );
  const liveStats = React.useMemo(() => {
    if (buckets.length === 0) return null;
    let totalAll = 0;
    let olderAll = 0;
    let windowAll = 0;
    let windowNeed = 0;
    for (const b of buckets) {
      const bTotal = Object.values(b.oa).reduce((acc, v) => acc + (v ?? 0), 0);
      totalAll += bTotal;
      const isOlder = b.max_age == null || b.max_age > localThreshold;
      if (isOlder) {
        olderAll += bTotal;
      } else {
        windowAll += bTotal;
        for (const g of activeNeedGroups) {
          windowNeed += b.oa[g] ?? 0;
        }
      }
    }
    return {
      olderShare: totalAll > 0 ? olderAll / totalAll : 0,
      windowNeedShare: windowAll > 0 ? windowNeed / windowAll : 0,
    };
  }, [buckets, localThreshold, activeNeedGroups]);

  const heatmap = age.data?.heatmap;
  const mixRows = React.useMemo(() => (heatmap ? ageMixRows(heatmap) : []), [heatmap]);
  const mixBars = React.useMemo(
    () =>
      mixRows.map((row) => ({
        label: String(row.citingYear),
        parts: [
          ...(row.shares.under0 > 0
            ? [
                {
                  id: "under0",
                  label: t("tabs.age.mixBuckets.under0"),
                  color: citedAgeMixColor("under0"),
                  value: row.shares.under0,
                },
              ]
            : []),
          ...AGE_MIX_GROUPS.map((group) => ({
            id: group,
            label: t(`tabs.age.mixBuckets.${group}`),
            color: citedAgeMixColor(group),
            value: row.shares[group],
          })),
        ],
      })),
    [mixRows, t],
  );
  const mixLegend: string[] = [
    ...(mixRows.some((row) => row.shares.under0 > 0) ? (["under0"] as const) : []),
    ...AGE_MIX_GROUPS,
  ];
  const medianSeries = React.useMemo(
    () => [
      {
        id: "median",
        label: t("tabs.age.medianLine"),
        color: "var(--primary)",
        points: mixRows.map((row) => ({ x: row.citingYear, y: row.median })),
      },
    ],
    [mixRows, t],
  );

  const overall = age.data?.overall;
  const unit = unitLabels[params.unit];
  const unitHead = unit.charAt(0).toUpperCase() + unit.slice(1);

  const sortedPublishers = React.useMemo(() => {
    const rows = [...(age.data?.publishers ?? [])];
    rows.sort((a, b) => {
      let cmp = 0;
      if (sortKey === "publisher") {
        cmp = publisherRowLabel(a.publisher_id, a.publisher_name, t).localeCompare(
          publisherRowLabel(b.publisher_id, b.publisher_name, t),
        );
      } else if (sortKey === "references") {
        cmp = a.references - b.references;
      } else if (sortKey === "median") {
        cmp = (a.median ?? -1) - (b.median ?? -1);
      } else if (sortKey === "older") {
        cmp = (a.older_share ?? -1) - (b.older_share ?? -1);
      } else {
        cmp = (a.window_closed_share ?? -1) - (b.window_closed_share ?? -1);
      }
      return sortDir === "asc" ? cmp : -cmp;
    });
    return rows;
  }, [age.data?.publishers, sortKey, sortDir, t]);

  // age.csv takes the threshold the slider sets, appended to the filter
  // query the CSV builder makes.
  const base = citedCsvHref(inst, "age.csv", params.filters, params.unit);
  const ageCsvHref = `${base}${base.includes("?") ? "&" : "?"}threshold=${localThreshold}`;

  const states = (
    <>
      {age.isPending && <ListSkeletonRows rows={6} />}
      {age.isError && <CitedError error={age.error} retry={() => age.refetch()} />}
      {age.data && buckets.length === 0 && (
        <CitedEmpty
          message={t("tabs.age.empty")}
          hasFilters={hasActiveCitedFilters(params)}
          onClear={() => update({ filters: {} })}
        />
      )}
    </>
  );

  return (
    <div>
      {overall && (
        <section aria-labelledby="cited-age-overall-title" className="mb-8">
          <h2 id="cited-age-overall-title" className="text-base font-semibold">
            {t("tabs.age.overallTitle")}
          </h2>
          <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
            <StatCard
              label={t("tabs.age.median")}
              value={fmtOne(overall.median)}
              hint={t("tabs.age.medianHint")}
            />
            <StatCard
              label={t("tabs.age.p25")}
              value={fmtOne(overall.p25)}
              hint={t("tabs.age.p25Hint")}
            />
            <StatCard
              label={t("tabs.age.p75")}
              value={fmtOne(overall.p75)}
              hint={t("tabs.age.p75Hint")}
            />
            <StatCard
              label={t("tabs.age.olderShareLabel")}
              value={pct(liveStats?.olderShare ?? overall.older_share)}
              hint={t("tabs.age.olderShareLabelHint")}
            />
            <StatCard
              label={t("tabs.age.windowNeedLabel")}
              value={pct(liveStats?.windowNeedShare ?? overall.window_closed_share)}
              hint={t("tabs.age.windowNeedLabelHint")}
            />
          </div>
        </section>
      )}

      {heatmap && mixRows.length > 0 && (
        <section aria-labelledby="cited-age-mix-title" className="mb-8">
          <h2 id="cited-age-mix-title" className="text-base font-semibold">
            {t("tabs.age.mixTitle")}
          </h2>
          <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
            {t("tabs.age.mixCaption")}
          </p>

          <Card className="mt-3 overflow-hidden">
            <CardContent className="pt-6">
              <Heatmap
                xLabels={heatmap.x_years.map(String)}
                yLabels={heatmap.y_years.map(String)}
                values={heatmap.cells}
                xName={t("tabs.age.mixPubName")}
                yName={t("tabs.age.mixCitingName")}
                formatValue={formatInt}
                cellLabel={(x, y, v) =>
                  t("tabs.age.mixCell", { pub: x, citing: y, count: formatInt(v ?? 0) })
                }
                xTickStep={5}
              />
            </CardContent>
          </Card>

          <Card className="mt-4">
            <CardContent className="pt-6">
              <div className="mb-3 flex flex-wrap gap-x-4 gap-y-1">
                {mixLegend.map((key) => (
                  <span
                    key={key}
                    className="inline-flex items-center gap-1.5 text-xs text-[var(--muted-foreground)]"
                  >
                    <span
                      aria-hidden
                      className="inline-block size-2.5 rounded-sm"
                      style={{ backgroundColor: citedAgeMixColor(key) }}
                    />
                    {t(`tabs.age.mixBuckets.${key}`)}
                  </span>
                ))}
              </div>
              <Histogram
                bars={mixBars}
                xName={t("tabs.age.mixCitingName")}
                formatValue={(value) => `${Math.round(value)}%`}
                ariaLabel={t("tabs.age.histMixAria", { unit })}
              />
              <div className="mt-4">
                <LineChart
                  series={medianSeries}
                  height={180}
                  yLabel={t("tabs.age.medianYLabel")}
                  formatValue={fmtOne}
                  ariaLabel={t("tabs.age.medianAria")}
                />
              </div>
              <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                {t("tabs.age.mixHistCaption")}
              </p>
            </CardContent>
          </Card>
        </section>
      )}

      <section aria-labelledby="cited-age-hist-title">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="cited-age-hist-title" className="text-base font-semibold">
            {t("tabs.age.histTitle")}
          </h2>
          <GapCsvButton href={ageCsvHref} />
        </div>
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("tabs.age.csvNote")}</p>

        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
          <label
            htmlFor="cited-age-threshold"
            className="flex min-w-0 items-center gap-2 text-[var(--muted-foreground)]"
          >
            <span>{t("tabs.age.thresholdLabel")}</span>
            <input
              id="cited-age-threshold"
              type="range"
              min={0}
              max={30}
              step={1}
              value={localThreshold}
              onChange={(e) => {
                const v = Number.parseInt(e.target.value, 10);
                if (!Number.isNaN(v)) handleThresholdChange(v);
              }}
              className="w-40 accent-[var(--primary)]"
            />
            <span className="font-medium tabular-nums text-[var(--foreground)]">
              {t("tabs.age.thresholdValue", { count: localThreshold })}
            </span>
          </label>
          {(liveStats || overall) && (
            <span className="text-[var(--muted-foreground)]">
              {t("tabs.age.olderLine", {
                share: pct(liveStats?.olderShare ?? overall?.older_share),
              })}
            </span>
          )}
        </div>

        <Card className="relative mt-3 overflow-hidden">
          <LoadingBar active={age.isFetching && !age.isPending} />
          <CardContent className="pt-6">
            {states}
            {age.data && buckets.length > 0 && (
              <>
                <div className="mb-3 flex flex-wrap gap-x-4 gap-y-1">
                  {READ_SPLIT_KEYS.map((key) => (
                    <span
                      key={key}
                      className="inline-flex items-center gap-1.5 text-xs text-[var(--muted-foreground)]"
                    >
                      <span
                        aria-hidden
                        className="inline-block size-2.5 rounded-sm"
                        style={{ backgroundColor: READ_SPLIT_COLORS[key] }}
                      />
                      {readLabels[key]}
                    </span>
                  ))}
                </div>
                <Histogram
                  bars={bars}
                  xName={t("tabs.age.ageName")}
                  formatValue={formatInt}
                  marker={marker}
                  ariaLabel={t("tabs.age.histAria", { unit })}
                />
                <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                  {t("tabs.age.histCaption", { unit })}
                  {hasNegBucket && ` ${t("tabs.age.negBucketNote")}`}
                </p>
              </>
            )}
          </CardContent>
        </Card>
      </section>

      {overall && (
        <section aria-labelledby="cited-age-pub-title" className="mt-8">
          <h2 id="cited-age-pub-title" className="text-base font-semibold">
            {t("tabs.age.pubTitle")}
          </h2>
          <p className="mt-2 text-xs text-[var(--muted-foreground)]">
            {t("tabs.age.pubCaption", { unit })} {t("shared.needDefsPrefix")}{" "}
            {t(`shared.needDefs.${needsDefKey(params.filters.need)}`)}
          </p>
          {age.data && sortedPublishers.length > 0 && (
            <Card className="relative mt-3 overflow-hidden">
              <CardContent className="pt-6">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead
                        aria-sort={
                          sortKey === "publisher"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortHead
                          label={t("tabs.age.publisher")}
                          hint={t("tabs.age.publisherHint")}
                          direction={sortKey === "publisher" ? sortDir : null}
                          natural="asc"
                          onClick={() => toggleSort("publisher")}
                        />
                      </TableHead>
                      <TableHead
                        className="text-right"
                        aria-sort={
                          sortKey === "references"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortHead
                          label={t("tabs.age.refsHead", { unit: unitHead })}
                          hint={t("tabs.age.refsHeadHint")}
                          direction={sortKey === "references" ? sortDir : null}
                          natural="desc"
                          onClick={() => toggleSort("references")}
                        />
                      </TableHead>
                      <TableHead className="text-right" hint={t("tabs.age.p25Hint")}>
                        {t("tabs.age.p25")}
                      </TableHead>
                      <TableHead
                        className="text-right"
                        aria-sort={
                          sortKey === "median"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortHead
                          label={t("tabs.age.median")}
                          hint={t("tabs.age.medianHint")}
                          direction={sortKey === "median" ? sortDir : null}
                          natural="desc"
                          onClick={() => toggleSort("median")}
                        />
                      </TableHead>
                      <TableHead className="text-right" hint={t("tabs.age.p75Hint")}>
                        {t("tabs.age.p75")}
                      </TableHead>
                      <TableHead
                        className="text-right"
                        aria-sort={
                          sortKey === "older"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortHead
                          label={t("tabs.age.olderShareLabel")}
                          hint={t("tabs.age.olderShareLabelHint")}
                          direction={sortKey === "older" ? sortDir : null}
                          natural="desc"
                          onClick={() => toggleSort("older")}
                        />
                      </TableHead>
                      <TableHead
                        className="text-right"
                        aria-sort={
                          sortKey === "window"
                            ? sortDir === "asc"
                              ? "ascending"
                              : "descending"
                            : "none"
                        }
                      >
                        <SortHead
                          label={t("tabs.age.windowNeedLabel")}
                          hint={t("tabs.age.windowNeedLabelHint")}
                          direction={sortKey === "window" ? sortDir : null}
                          natural="desc"
                          onClick={() => toggleSort("window")}
                        />
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {sortedPublishers.map((p) => (
                      <TableRow key={p.publisher_id ?? p.publisher_name ?? "unknown"}>
                        <TableCell className="max-w-52 truncate">
                          {publisherRowLabel(p.publisher_id, p.publisher_name, t)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatInt(p.references)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{fmtOne(p.p25)}</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {fmtOne(p.median)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{fmtOne(p.p75)}</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {pct(p.older_share)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {pct(p.window_closed_share)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}
        </section>
      )}
    </div>
  );
}

export default AgeTab;
