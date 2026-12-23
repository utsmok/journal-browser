"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import { Histogram } from "@/components/charts/histogram";
import { LineChart } from "@/components/charts/line-chart";
import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import {
  mixPeriodLabel,
  oaShareOf,
  profileTarget,
  smallMultipleDomain,
  type CitedUnitProfileLevel,
} from "@/components/cited/units-helpers";
import { CitedError, fmtGrowthPp, fmtOne, pct, selectClass } from "@/components/cited/shared";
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
import { useCitedUnitProfile } from "@/hooks/use-api";
import { useSiteMeta } from "@/hooks/use-site-meta";
import type { CitedSearchParams } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { formatInt } from "@/lib/format";

type CitedFacets = components["schemas"]["CitedFacets"];
type FacetCount = components["schemas"]["FacetCount"];

const LEVELS: readonly CitedUnitProfileLevel[] = ["faculty", "group", "institute"];

/** Faint decorative bar strip of the citing works per year, drawn under
 * the small multiples and the similarity line so the reader can judge
 * how much data backs each panel. */
function WorksStripQuiet({ works }: { works: number[] }) {
  const max = Math.max(1, ...works);
  const n = works.length;
  return (
    <svg
      aria-hidden
      viewBox="0 0 100 100"
      preserveAspectRatio="none"
      className="block h-2.5 w-full"
    >
      {works.map((v, i) => (
        <rect
          key={i}
          x={(i / n) * 100 + 0.5}
          y={100 - (v / max) * 100}
          width={(100 / n) * 0.7}
          height={(v / max) * 100}
          fill="var(--muted-foreground)"
          opacity={0.4}
        />
      ))}
    </svg>
  );
}

/** One small-multiple panel: a data-scaled line (see smallMultipleDomain)
 * with its last value, the works strip, and the axis range. */
function MiniYearChart({
  name,
  years,
  values,
  works,
  formatValue,
  ariaLabel,
}: {
  name: string;
  years: number[];
  values: (number | null)[];
  works: number[];
  formatValue: (value: number) => string;
  ariaLabel: string;
}) {
  const t = useTranslations("citedUnits");
  const { lo, hi } = smallMultipleDomain(values);
  const n = years.length;
  const x = (i: number) => ((i + 0.5) / n) * 100;
  const y = (v: number) => 100 - ((v - lo) / (hi - lo)) * 100;
  let lastIndex = -1;
  let lastValue: number | null = null;
  values.forEach((v, i) => {
    if (v !== null) {
      lastIndex = i;
      lastValue = v;
    }
  });
  const runs: string[] = [];
  let current: string[] = [];
  for (const [i, v] of values.entries()) {
    if (v === null) {
      if (current.length > 1) runs.push(current.join(" "));
      current = [];
    } else {
      current.push(`${x(i)},${y(v)}`);
    }
  }
  if (current.length > 1) runs.push(current.join(" "));
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <h4 className="text-xs font-medium text-[var(--muted-foreground)]">{name}</h4>
        {lastValue !== null && (
          <span className="text-sm font-semibold tabular-nums">{formatValue(lastValue)}</span>
        )}
      </div>
      <svg
        role="img"
        aria-label={ariaLabel}
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        className="mt-1 block h-16 w-full"
      >
        {runs.map((points) => (
          <polyline
            key={points}
            points={points}
            fill="none"
            stroke="var(--primary)"
            strokeWidth={2}
            strokeLinecap="round"
            strokeLinejoin="round"
            vectorEffect="non-scaling-stroke"
          />
        ))}
        {lastValue !== null && lastIndex >= 0 && (
          <circle cx={x(lastIndex)} cy={y(lastValue)} r={2} fill="var(--primary)" />
        )}
      </svg>
      <div className="mt-0.5">
        <WorksStripQuiet works={works} />
      </div>
      <p className="mt-0.5 flex justify-between text-[10px] tabular-nums text-[var(--muted-foreground)]">
        <span>{formatValue(lo)}</span>
        <span>{formatValue(hi)}</span>
      </p>
      <div className="sr-only">
        <table>
          <caption>{ariaLabel}</caption>
          <thead>
            <tr>
              <th scope="col">{t("table.year")}</th>
              <th scope="col">{name}</th>
              <th scope="col">{t("table.citingWorks")}</th>
            </tr>
          </thead>
          <tbody>
            {years.map((year, i) => (
              <tr key={year}>
                <td>{year}</td>
                <td>{values[i] === null ? "—" : formatValue(values[i] as number)}</td>
                <td>{works[i]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** Units view: pick a faculty, research group or institute and read its
 * citing profile. The picker drives the page's `level` and `units`
 * filters, so the profile always matches the URL and the filter chips. */
export function UnitsView({
  params,
  update,
  facets,
  unitCoverage,
  provisional,
}: {
  params: CitedParams;
  update: UpdateCitedParams;
  facets: CitedFacets | undefined;
  unitCoverage: number | null;
  provisional: boolean;
}) {
  const t = useTranslations("citedUnits");
  const tcited = useTranslations("cited");
  const site = useSiteMeta();
  const { level, unit } = profileTarget(params.filters);
  // The profile reads the current calendar year only when the page has
  // opted into the incomplete citing year.
  const readsIncompleteYear = provisional && params.filters.partial === true;

  const setFilter = (patch: Partial<CitedSearchParams>) =>
    update({ filters: { ...params.filters, ...patch } });

  // The profile endpoint takes `level` and `unit` as its own parameters;
  // passing the unit filter again would double-filter the request.
  const profileFilters = React.useMemo(() => {
    const { level: _level, units: _units, ...rest } = params.filters;
    return rest;
  }, [params.filters]);
  const profile = useCitedUnitProfile(profileFilters, level, unit ?? "");

  // Facet values for the chosen level; the "none" bundle has no profile.
  // A unit outside the capped facet list stays selectable.
  const facetUnits = (facets?.units ?? []).filter((f) => f.value !== "none");
  const unitOptions: FacetCount[] =
    unit && !facetUnits.some((f) => f.value === unit)
      ? [{ value: unit, label: unit, count: 0 }, ...facetUnits]
      : facetUnits;

  const years = profile.data?.years ?? [];
  const workValues = years.map((y) => y.citing_works);
  const mixLabels = profile.data ? mixPeriodLabel(profile.data.mix_periods) : undefined;

  return (
    <section aria-labelledby="cited-view-title" className="mt-4">
      <h2 id="cited-view-title" className="max-w-prose text-lg font-semibold">
        {tcited("tabs.units.question")}
      </h2>

      <Card className="relative mt-3 overflow-hidden">
        <LoadingBar active={profile.isFetching && !profile.isPending} />
        <CardContent className="pt-6">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <label htmlFor="units-level" className="text-sm font-medium">
              {t("picker.levelLabel")}
            </label>
            <select
              id="units-level"
              value={level}
              onChange={(event) =>
                setFilter({
                  level: event.target.value as CitedSearchParams["level"],
                  units: undefined,
                })
              }
              className={selectClass}
            >
              {LEVELS.map((value) => (
                <option key={value} value={value}>
                  {tcited(`filters.level_${value}`)}
                </option>
              ))}
            </select>
            <label htmlFor="units-unit" className="text-sm font-medium">
              {t("picker.unitLabel")}
            </label>
            <select
              id="units-unit"
              value={unit ?? ""}
              onChange={(event) =>
                setFilter({ units: event.target.value ? [event.target.value] : undefined })
              }
              className={selectClass}
            >
              <option value="">{t("picker.unitPlaceholder")}</option>
              {unitOptions.map((f) => (
                <option key={f.value} value={f.value}>
                  {f.label ?? f.value}
                </option>
              ))}
            </select>
            {unitCoverage != null && (
              <p className="text-xs text-[var(--muted-foreground)]">
                {t("picker.coverage", { share: pct(unitCoverage) })}
              </p>
            )}
          </div>

          {!unit ? (
            <p className="mt-4 max-w-prose text-sm text-[var(--muted-foreground)]">
              {t("picker.prompt")}
            </p>
          ) : profile.isPending ? (
            <div className="mt-4">
              <ListSkeletonRows rows={8} />
            </div>
          ) : profile.isError ? (
            <div className="mt-4">
              <CitedError error={profile.error} retry={() => void profile.refetch()} />
            </div>
          ) : years.length === 0 ? (
            <p className="mt-4 max-w-prose text-sm text-[var(--muted-foreground)]">{t("empty")}</p>
          ) : (
            <>
              {readsIncompleteYear && (
                <p className="mt-3 text-xs text-[var(--muted-foreground)]">
                  {tcited("yearsPartial", { inst: site.short || site.name })}
                </p>
              )}

              <div className="mt-4 grid gap-6 lg:grid-cols-2">
                <div>
                  <h3 className="text-sm font-semibold">{t("perWork.title")}</h3>
                  <LineChart
                    series={[
                      {
                        id: "per-work",
                        label: t("perWork.title"),
                        color: "#2563eb",
                        points: years.map((y) => ({ x: y.year, y: y.refs_per_work })),
                      },
                    ]}
                    yHeadroom
                    yLabel={t("perWork.title")}
                    formatValue={fmtOne}
                    ariaLabel={t("perWork.aria")}
                  />
                </div>
                <div>
                  <h3 className="text-sm font-semibold">{t("works.title")}</h3>
                  <Histogram
                    bars={years.map((y) => ({
                      label: String(y.year),
                      parts: [
                        {
                          id: "works",
                          label: t("works.title"),
                          color: "var(--muted-foreground)",
                          value: y.citing_works,
                        },
                      ],
                    }))}
                    xName={tcited("tabs.trend.citingYear")}
                    formatValue={formatInt}
                    ariaLabel={t("works.aria")}
                  />
                  <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                    {t("works.caption")}
                  </p>
                </div>
              </div>

              <h3 className="mt-6 text-sm font-semibold">{t("small.title")}</h3>
              <div className="mt-2 grid grid-cols-2 gap-x-6 gap-y-4 lg:grid-cols-4">
                <MiniYearChart
                  name={t("small.needsAccess")}
                  years={years.map((y) => y.year)}
                  values={years.map((y) => y.needs_access_share)}
                  works={workValues}
                  formatValue={pct}
                  ariaLabel={t("small.aria", { name: t("small.needsAccess") })}
                />
                <MiniYearChart
                  name={t("small.readCovered")}
                  years={years.map((y) => y.year)}
                  values={years.map((y) => y.read_covered_share)}
                  works={workValues}
                  formatValue={pct}
                  ariaLabel={t("small.aria", { name: t("small.readCovered") })}
                />
                <MiniYearChart
                  name={t("small.medianAge")}
                  years={years.map((y) => y.year)}
                  values={years.map((y) => y.median_age ?? null)}
                  works={workValues}
                  formatValue={fmtOne}
                  ariaLabel={t("small.aria", { name: t("small.medianAge") })}
                />
                <MiniYearChart
                  name={t("small.oa")}
                  years={years.map((y) => y.year)}
                  values={years.map((y) => oaShareOf(y.oa))}
                  works={workValues}
                  formatValue={pct}
                  ariaLabel={t("small.aria", { name: t("small.oa") })}
                />
              </div>

              <h3 className="mt-6 text-sm font-semibold">{t("journals.title")}</h3>
              <div className="mt-2 overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead hint={t("journals.journalHint")}>
                        {t("journals.journal")}
                      </TableHead>
                      <TableHead className="text-right" hint={t("journals.referencesHint")}>
                        {t("journals.references")}
                      </TableHead>
                      <TableHead className="text-right" hint={t("journals.shareHint")}>
                        {t("journals.share")}
                      </TableHead>
                      <TableHead className="text-right" hint={t("journals.relativeHint")}>
                        {t("journals.relative")}
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {(profile.data?.top_journals ?? []).map((row) => (
                      <TableRow key={row.source_id}>
                        <TableCell className="max-w-72 truncate">
                          {row.name ?? row.source_id}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatInt(row.references)}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">{pct(row.share)}</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {row.relative_share != null ? `${row.relative_share.toFixed(1)}x` : "—"}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              <p className="mt-2 max-w-prose text-xs text-[var(--muted-foreground)]">
                {t("journals.floor")}
              </p>

              <div className="mt-6 grid gap-6 lg:grid-cols-2">
                <div>
                  <h3 className="text-sm font-semibold">{t("mix.title")}</h3>
                  <div className="mt-2 overflow-x-auto">
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead hint={t("mix.journalHint")}>{t("mix.journal")}</TableHead>
                          <TableHead className="text-right" hint={t("mix.shareHint")}>
                            {t("mix.shareA", { period: mixLabels?.a ?? "" })}
                          </TableHead>
                          <TableHead className="text-right" hint={t("mix.shareHint")}>
                            {t("mix.shareB", { period: mixLabels?.b ?? "" })}
                          </TableHead>
                          <TableHead className="text-right" hint={t("mix.changeHint")}>
                            {t("mix.change")}
                          </TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {(profile.data?.mix ?? []).map((row) => (
                          <TableRow key={row.source_id}>
                            <TableCell className="max-w-64 truncate">
                              {row.name ?? row.source_id}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {pct(row.share_a)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {pct(row.share_b)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {fmtGrowthPp(row.change)}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                  <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                    {mixLabels
                      ? t("mix.caption", { a: mixLabels.a, b: mixLabels.b })
                      : t("mix.caption", { a: "", b: "" })}
                  </p>
                </div>
                <div>
                  <h3 className="text-sm font-semibold">{t("similarity.title")}</h3>
                  <LineChart
                    series={[
                      {
                        id: "similarity",
                        label: t("similarity.title"),
                        color: "#059669",
                        points: (profile.data?.mix_similarity ?? []).map((p) => ({
                          x: p.year,
                          y: p.similarity,
                        })),
                      },
                    ]}
                    yLabel="0–1"
                    formatValue={(value) => value.toFixed(2)}
                    ariaLabel={t("similarity.aria")}
                  />
                  <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                    {t("similarity.caption")}
                  </p>
                  <div className="mt-2">
                    <WorksStripQuiet works={workValues} />
                  </div>
                </div>
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </section>
  );
}
