"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import { Heatmap } from "@/components/charts/heatmap";
import { Histogram } from "@/components/charts/histogram";
import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import {
  CitedEmpty,
  CitedError,
  fmtOne,
  oaParts,
  pct,
  publisherRowLabel,
  useCitedOaLabels,
  useCitedUnitLabels,
  needsDefKey,
} from "@/components/cited/shared";
import { GapCsvButton } from "@/components/gap-csv-button";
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
import { useCitedAge } from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import { citedCsvHref } from "@/lib/api";
import { formatInt } from "@/lib/format";

/** One percentile fact of the overall stats. */
function StatCard({ label, value }: { label: string; value: string }) {
  return (
    <Card>
      <CardContent className="p-4">
        <p className="text-xs font-medium text-[var(--muted-foreground)]">{label}</p>
        <p className="mt-1 text-xl font-bold tabular-nums">{value}</p>
      </CardContent>
    </Card>
  );
}

/** Age tab: how old the cited works are. Three views of `age_years`: a
 * histogram split by OA group with a backfile threshold slider, a citing
 * year x publication-year heatmap, and per-publisher percentiles. The
 * threshold lives in the URL (`threshold`). */
export function AgeTab({ params, update }: { params: CitedParams; update: UpdateCitedParams }) {
  const t = useTranslations("cited");
  const inst = useInstitution();
  const unitLabels = useCitedUnitLabels();
  const oaLabels = useCitedOaLabels();

  const threshold = params.threshold ?? 10;
  const age = useCitedAge(params.filters, params.unit, threshold);

  const buckets = age.data?.histogram ?? [];
  const bars = buckets.map((bucket) => ({
    label: bucket.label,
    parts: oaParts(bucket.oa, oaLabels),
  }));
  // The first bucket beyond the threshold marks where "older than N" starts.
  const markerIndex = buckets.findIndex(
    (bucket) => bucket.max_age == null || bucket.max_age > threshold,
  );
  const marker =
    markerIndex >= 0
      ? { index: markerIndex, label: t("tabs.age.markerLabel", { count: threshold }) }
      : undefined;

  const heat = age.data?.heatmap;
  const heatValues = heat
    ? heat.y_years.map((_, r) => [heat.earlier[r] ?? 0, ...(heat.cells[r] ?? [])])
    : [];
  const heatXLabels = heat ? [t("tabs.age.earlier"), ...heat.x_years.map(String)] : [];

  const overall = age.data?.overall;
  const unit = unitLabels[params.unit];
  const unitHead = unit.charAt(0).toUpperCase() + unit.slice(1);

  // age.csv takes the threshold the slider sets, appended to the filter
  // query the CSV builder makes.
  const base = citedCsvHref(inst, "age.csv", params.filters, params.unit);
  const ageCsvHref = `${base}${base.includes("?") ? "&" : "?"}threshold=${threshold}`;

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
              value={threshold}
              onChange={(e) => {
                const v = Number.parseInt(e.target.value, 10);
                update({ threshold: Number.isNaN(v) || v === 10 ? undefined : v });
              }}
              className="w-40 accent-[var(--primary)]"
            />
            <span className="font-medium tabular-nums text-[var(--foreground)]">
              {t("tabs.age.thresholdValue", { count: threshold })}
            </span>
          </label>
          {overall && (
            <span className="text-[var(--muted-foreground)]">
              {t("tabs.age.olderLine", { share: pct(overall.older_share) })}
            </span>
          )}
        </div>

        <Card className="relative mt-3 overflow-hidden">
          <LoadingBar active={age.isFetching && !age.isPending} />
          <CardContent className="pt-6">
            {states}
            {age.data && buckets.length > 0 && (
              <>
                <Histogram
                  bars={bars}
                  xName={t("tabs.age.ageName")}
                  formatValue={formatInt}
                  marker={marker}
                  ariaLabel={t("tabs.age.histAria", { unit })}
                />
                <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                  {t("tabs.age.histCaption", { unit })}
                </p>
              </>
            )}
          </CardContent>
        </Card>
      </section>

      {heat && heat.y_years.length > 0 && (
        <section aria-labelledby="cited-age-heat-title" className="mt-8">
          <h2 id="cited-age-heat-title" className="text-base font-semibold">
            {t("tabs.age.heatTitle")}
          </h2>
          <Card className="relative mt-3 overflow-hidden">
            <LoadingBar active={age.isFetching && !age.isPending} />
            <CardContent className="pt-6">
              <Heatmap
                xLabels={heatXLabels}
                yLabels={heat.y_years.map(String)}
                values={heatValues}
                xName={t("tabs.age.pubYearName")}
                yName={t("tabs.age.citingYearName")}
                formatValue={formatInt}
                cellLabel={(x, y, value) =>
                  t("tabs.age.cellAria", { citing: y, published: x, count: value ?? 0 })
                }
              />
              <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                {t("tabs.age.heatCaption", { unit })}
              </p>
            </CardContent>
          </Card>
        </section>
      )}

      {overall && (
        <section aria-labelledby="cited-age-pub-title" className="mt-8">
          <h2 id="cited-age-pub-title" className="text-base font-semibold">
            {t("tabs.age.pubTitle")}
          </h2>
          <div className="mt-3 grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
            <StatCard label={t("tabs.age.median")} value={fmtOne(overall.median)} />
            <StatCard label={t("tabs.age.p25")} value={fmtOne(overall.p25)} />
            <StatCard label={t("tabs.age.p75")} value={fmtOne(overall.p75)} />
            <StatCard label={t("tabs.age.olderShareLabel")} value={pct(overall.older_share)} />
            <StatCard
              label={t("tabs.age.windowClosedLabel")}
              value={pct(overall.window_closed_share)}
            />
          </div>
          <p className="mt-2 text-xs text-[var(--muted-foreground)]">
            {t("tabs.age.pubCaption", { unit })} {t("shared.needDefsPrefix")}{" "}
            {t(`shared.needDefs.${needsDefKey(params.filters.need)}`)}
          </p>
          {age.data && age.data.publishers.length > 0 && (
            <Card className="relative mt-3 overflow-hidden">
              <CardContent className="pt-6">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("tabs.age.publisher")}</TableHead>
                      <TableHead className="text-right">
                        {t("tabs.age.refsHead", { unit: unitHead })}
                      </TableHead>
                      <TableHead className="text-right">{t("tabs.age.p25")}</TableHead>
                      <TableHead className="text-right">{t("tabs.age.median")}</TableHead>
                      <TableHead className="text-right">{t("tabs.age.p75")}</TableHead>
                      <TableHead className="text-right">{t("tabs.age.olderShareLabel")}</TableHead>
                      <TableHead className="text-right">
                        {t("tabs.age.windowClosedLabel")}
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {age.data.publishers.map((p) => (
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
