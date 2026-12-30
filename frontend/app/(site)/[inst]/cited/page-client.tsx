"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import { ActiveFiltersBar, type ActiveFilterChip } from "@/components/active-filters-bar";
import AgeTab from "@/components/cited/age-tab";
import {
  citedView,
  completeRange,
  defaultCitingWindow,
  incompleteYearsLabel,
  rangeEnd,
  type CitedParams,
  type CitedView,
  type UpdateCitedParams,
  withEnd,
} from "@/components/cited/cited-params";
import { CitedFilters, languageLabel, NeedSwitch } from "@/components/cited/filters";
import JournalsTab from "@/components/cited/journals-tab";
import CocitationTab from "@/components/cited/cocitation-tab";
import CitingTab from "@/components/cited/citing-tab";
import { PublisherTable } from "@/components/cited/publisher-table";
import { CitedSources } from "@/components/cited/sources";
import { SummaryHeader } from "@/components/cited/summary-header";
import TrendTab from "@/components/cited/trend-tab";
import WorksTab from "@/components/cited/works-tab";
import { useCitedParams } from "@/components/cited/use-cited-params";
import { UnitsView } from "@/components/cited/units-view";
import { OverviewView } from "@/components/cited/overview-view";
import { GapsView } from "@/components/cited/gaps-view";
import { OaView } from "@/components/cited/oa-view";
import { AgreementsView } from "@/components/cited/agreements-view";
import { CitedError, sourceTypeLabel, useCitedOaLabels } from "@/components/cited/shared";
import { FilterLayout } from "@/components/filter-layout";
import { GapCsvButton } from "@/components/gap-csv-button";
import { PageTabs } from "@/components/page-tabs";
import { TabPanel, Tabs } from "@/components/ui/tabs";
import { useCitedSummary } from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import { useSiteMeta } from "@/hooks/use-site-meta";
import { useYearRange } from "@/hooks/use-year-filter";
import {
  CITED_MULTI_KEYS,
  citedCsvHref,
  type CitedMultiKey,
  type CitedSearchParams,
} from "@/lib/api";
import type { components } from "@/lib/api-types";

type CitedFacets = components["schemas"]["CitedFacets"];

const TABS = ["overview", "gaps", "agreements", "openaccess", "units", "explore"] as const;
const EXPLORE_VIEWS = [
  "publishers",
  "journals",
  "works",
  "citing",
  "cocitation",
  "trend",
  "age",
] as const;

/** The global year lens becomes the `cy` filter: an open side writes an
 * open range, no lens leaves the URL's `cy` alone. */
function cyOf(yearFrom: number | undefined, yearTo: number | undefined): string | undefined {
  if (yearFrom !== undefined && yearTo !== undefined) return `${yearFrom}-${yearTo}`;
  if (yearFrom !== undefined) return `${yearFrom}-`;
  if (yearTo !== undefined) return `-${yearTo}`;
  return undefined;
}

type Translator = (key: string, values?: Record<string, string | number>) => string;

function toggleOut(current: string[] | undefined, value: string): string[] | undefined {
  const next = (current ?? []).filter((v) => v !== value);
  return next.length > 0 ? next : undefined;
}

/** Dismissible chips for every active filter; removing one restores that
 * dimension's default. */
function buildChips(
  t: Translator,
  params: CitedParams,
  facets: CitedFacets | undefined,
  oaLabels: Record<string, string>,
  onChange: UpdateCitedParams,
): ActiveFilterChip[] {
  const f = params.filters;
  const setFilter = (patch: Partial<CitedSearchParams>) =>
    onChange({ filters: { ...f, ...patch } });
  const facetLabel = (key: CitedMultiKey, value: string): string => {
    if (key === "oa" || key === "need") return oaLabels[value] ?? value;
    if (key === "lang") return languageLabel(value);
    if (key === "stype") return sourceTypeLabel(value, t);
    if (key === "units" && value === "none") {
      return t(`filters.unitsNone_${f.level ?? "faculty"}`);
    }
    if (facets && key in facets) {
      return facets[key]?.find((entry) => entry.value === value)?.label ?? value;
    }
    return value;
  };

  const chips: ActiveFilterChip[] = [];
  for (const key of CITED_MULTI_KEYS) {
    if (key === "need") continue;
    for (const value of f[key] ?? []) {
      chips.push({
        id: `${key}:${value}`,
        label: `${t(`filters.${key}`)}: ${facetLabel(key, value)}`,
        onRemove: () =>
          setFilter({ [key]: toggleOut(f[key], value) } as Partial<CitedSearchParams>),
      });
    }
  }
  if (f.cy)
    chips.push({
      id: "cy",
      label: `${t("filters.cy")}: ${f.cy}`,
      onRemove: () => setFilter({ cy: undefined }),
    });
  if (f.py)
    chips.push({
      id: "py",
      label: `${t("filters.py")}: ${f.py}`,
      onRemove: () => setFilter({ py: undefined }),
    });
  if (f.age)
    chips.push({
      id: "age",
      label: `${t("filters.age")}: ${f.age}`,
      onRemove: () => setFilter({ age: undefined }),
    });
  if (f.level && (f.units?.length ?? 0) > 0)
    chips.push({
      id: "level",
      label: t(`filters.level_${f.level}`),
      onRemove: () => setFilter({ level: undefined }),
    });
  if (f.deal)
    chips.push({
      id: "deal",
      label: `${t("filters.deal")}: ${f.deal === "yes" ? t("filters.dealYes") : t("filters.dealNo")}`,
      onRemove: () => setFilter({ deal: undefined }),
    });
  if (f.read)
    chips.push({
      id: "read",
      label: `${t("filters.read")}: ${f.read === "yes" ? t("filters.readYes") : t("filters.readNo")}`,
      onRemove: () => setFilter({ read: undefined }),
    });
  if (f.clean === false)
    chips.push({
      id: "clean",
      label: t("filters.cleanIncludedChip"),
      onRemove: () => setFilter({ clean: undefined }),
    });
  if (f.own === "exclude")
    chips.push({
      id: "own",
      label: `${t("filters.own")}: ${t("filters.ownExclude")}`,
      onRemove: () => setFilter({ own: undefined }),
    });
  return chips;
}

function activeFilterCount(p: CitedParams): number {
  const f = p.filters;
  return (
    CITED_MULTI_KEYS.reduce((n, key) => (key === "need" ? n : n + (f[key]?.length ?? 0)), 0) +
    (f.cy ? 1 : 0) +
    (f.py ? 1 : 0) +
    (f.age ? 1 : 0) +
    (f.level && (f.units?.length ?? 0) > 0 ? 1 : 0) +
    (f.deal ? 1 : 0) +
    (f.read ? 1 : 0) +
    (f.clean === false ? 1 : 0) +
    (f.own === "exclude" ? 1 : 0)
  );
}

function CitedPageInner() {
  const t = useTranslations("cited");
  const tc = useTranslations("common");
  const inst = useInstitution();
  const site = useSiteMeta();
  const { year_from, year_to } = useYearRange();
  const [params, update] = useCitedParams();
  const oaLabels = useCitedOaLabels();

  const lensCy = cyOf(year_from, year_to);
  const currentYear = new Date().getFullYear();
  // The last complete citing year. The first render uses the previous
  // calendar year; when the summary answers with a pin that differs, the
  // state change recomputes the window and the queries run again.
  const [completeMax, setCompleteMax] = React.useState(currentYear - 1);
  const defaultCy = defaultCitingWindow(completeMax, undefined, params.filters.partial);
  const fetchFilters = React.useMemo(
    () => ({
      ...params.filters,
      cy: completeRange(
        params.filters.cy ?? lensCy ?? defaultCy,
        completeMax,
        params.filters.partial,
      ),
    }),
    [params.filters, lensCy, defaultCy, completeMax],
  );
  // The header year lens sets the citing year for every request on the
  // page: the header, the views and the CSV files all read `scoped`.
  const scoped = React.useMemo(
    () => ({ ...params, filters: fetchFilters }),
    [params, fetchFilters],
  );
  const summary = useCitedSummary(fetchFilters, params.unit);
  React.useEffect(() => {
    const answered = summary.data?.year_range.complete_max;
    if (typeof answered === "number") setCompleteMax(answered);
  }, [summary.data]);
  const updating = summary.isFetching && !summary.isPending;

  const chips = React.useMemo(
    () => buildChips(t, params, summary.data?.facets, oaLabels, update),
    [t, params, summary.data?.facets, oaLabels, update],
  );

  const resetFilters = () =>
    update({ filters: params.filters.need ? { need: params.filters.need } : {} });

  // One labelled indicator names the active citing window and says whether
  // it is the view default (no `cy` in the URL, no year lens set).
  const windowIsDefault = !params.filters.cy && !lensCy;
  const displayMaxYear =
    summary.data?.year_range?.max != null
      ? params.filters.partial
        ? summary.data.year_range.max
        : Math.min(
            summary.data.year_range.max,
            summary.data.year_range.complete_max ?? summary.data.year_range.max,
          )
      : undefined;
  const allYears =
    summary.data?.year_range?.min != null && displayMaxYear !== undefined
      ? `${summary.data.year_range.min}–${displayMaxYear}`
      : "—";
  const windowLabel = windowIsDefault
    ? t("citingWindow.recent", { range: defaultCy })
    : t("citingWindow.set", { range: fetchFilters.cy ?? allYears });
  // The active range names a year above the last complete one only when
  // `partial` lifted the cap (a capped range never does).
  const activeEnd = rangeEnd(params.filters.cy ?? lensCy ?? defaultCy);
  const includesIncomplete =
    params.filters.partial === true && activeEnd !== undefined && activeEnd > completeMax;
  // year_range.max is the latest citing year with references, filters
  // aside: the newest incomplete year the checkbox can name.
  const windowSuffix = includesIncomplete
    ? " " +
      t("citingWindow.partialSuffix", {
        years: incompleteYearsLabel(
          summary.data?.year_range.max ?? undefined,
          completeMax,
          currentYear,
        ),
      })
    : "";

  // When the user explicitly pinned a `cy` range, toggling partial-year
  // inclusion shifts an endpoint at `completeMax` -> `currentYear` and back.
  // When `cy` is unset (the view default or the header year lens applies),
  // only toggle `partial` so the header year filter stays in control.
  const onIncludeIncomplete = (on: boolean) => {
    const f = params.filters;
    let cy = f.cy;
    if (on) {
      if (cy && rangeEnd(cy) === completeMax && !lensCy) cy = withEnd(cy, currentYear);
      update({ filters: { ...f, cy, partial: true } });
    } else {
      if (cy && rangeEnd(cy) === currentYear) cy = withEnd(cy, completeMax);
      const completeDefault = defaultCitingWindow(completeMax);
      if (cy && cy === completeDefault && !lensCy) cy = undefined;
      update({ filters: { ...f, cy, partial: undefined } });
    }
  };
  const activeEndYear = rangeEnd(fetchFilters.cy) ?? year_to;
  const pre2020 =
    activeEndYear !== undefined &&
    summary.data?.coverage.from_year != null &&
    activeEndYear < summary.data.coverage.from_year;

  // Drop the view options of the tab we leave, so URLs never carry dead
  // parameters. `pick` belongs to the trend view.
  const leaveView = (next: { tab: CitedParams["tab"]; view?: CitedView }) => {
    const keepQ =
      citedView(params) === "works" && (next.view === "works" || next.view === "citing");
    update({
      tab: next.tab,
      view: next.view,
      series: undefined,
      measure: undefined,
      smooth: undefined,
      split: undefined,
      other: undefined,
      threshold: undefined,
      fetched: undefined,
      q: next.view === undefined ? undefined : keepQ ? params.q : undefined,
      focus: undefined,
      pick: next.view === "trend" ? params.pick : [],
      oaAxis: undefined,
      oaRows: undefined,
      oaMode: undefined,
    });
  };

  const view = citedView(params);

  return (
    <div className="mx-auto max-w-screen-2xl px-4 py-10">
      <header>
        <h1 className="text-3xl font-bold text-balance">{t("title")}</h1>
        <SummaryHeader params={scoped} update={update} summary={summary.data} updating={updating} />
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center rounded-[var(--radius)] border border-[var(--border)] bg-[var(--muted)]/40 px-2.5 py-1 text-xs text-[var(--muted-foreground)]">
            {windowLabel}
            {windowSuffix}
          </span>
          <label className="inline-flex items-center gap-1.5 text-xs">
            <input
              type="checkbox"
              checked={params.filters.partial === true}
              onChange={(e) => onIncludeIncomplete(e.target.checked)}
            />
            {t("citingWindow.includePartial", {
              years: incompleteYearsLabel(
                summary.data?.year_range.max ?? undefined,
                completeMax,
                currentYear,
              ),
            })}
          </label>
          {pre2020 && (
            <p
              role="note"
              className="rounded-[var(--radius)] border border-amber-500/40 bg-amber-500/10 px-3 py-1 text-xs text-[var(--foreground)]"
            >
              {t("citingYearsPre2020", {
                from: String(summary.data?.coverage.from_year ?? 2020),
              })}
            </p>
          )}
        </div>
      </header>

      {summary.isError ? (
        <CitedError error={summary.error} retry={() => void summary.refetch()} />
      ) : (
        <Tabs value={params.tab} onValueChange={(tab) => leaveView({ tab })}>
          <PageTabs
            ariaLabel={t("tabs.aria")}
            className="mt-6"
            value={params.tab}
            onChange={(tab) => leaveView({ tab })}
            items={TABS.map((tab) => ({ value: tab, label: t(`tabs.${tab}.title`) }))}
          />

          <TabPanel value={params.tab}>
            <FilterLayout
              className="mt-5"
              filters={
                <CitedFilters
                  params={params}
                  facets={summary.data?.facets}
                  completeMax={completeMax}
                  onChange={update}
                  loading={summary.isPending}
                  updating={updating}
                />
              }
              aboveFilters={<NeedSwitch params={params} onChange={update} />}
              activeCount={activeFilterCount(params)}
              updating={updating}
              onReset={resetFilters}
            >
              <ActiveFiltersBar
                chips={chips}
                onClearAll={resetFilters}
                ariaLabel={tc("activeFilters.label")}
                clearLabel={tc("activeFilters.clearAll")}
              />

              {params.tab === "explore" ? (
                <Tabs
                  value={view ?? "publishers"}
                  onValueChange={(nextView) => leaveView({ tab: params.tab, view: nextView })}
                >
                  <PageTabs
                    ariaLabel={t("tabs.viewsAria")}
                    value={view ?? "publishers"}
                    onChange={(nextView) => leaveView({ tab: params.tab, view: nextView })}
                    items={EXPLORE_VIEWS.map((v) => ({
                      value: v,
                      label: t(`tabs.${v}.title`),
                    }))}
                  />
                  <TabPanel value={view ?? "publishers"}>
                    {view === "publishers" ? (
                      <section aria-labelledby="cited-publishers-title" className="mt-4">
                        <div className="flex flex-wrap items-baseline justify-between gap-2">
                          <h2 id="cited-publishers-title" className="text-base font-semibold">
                            {t("publishers.title")}
                          </h2>
                          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                            <GapCsvButton
                              href={citedCsvHref(inst, "publishers.csv", fetchFilters, params.unit)}
                            />
                            <p className="text-xs text-[var(--muted-foreground)]">
                              {t("publishers.csvNote")}
                            </p>
                          </div>
                        </div>
                        <div className="mt-3">
                          <PublisherTable
                            inst={inst}
                            params={scoped}
                            update={update}
                            provisional={
                              summary.data ? !summary.data.coverage.backfill_complete : true
                            }
                          />
                          {params.filters.partial === true && (
                            <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                              {t("yearsPartial", { inst: site.short || site.name })}
                            </p>
                          )}
                        </div>
                      </section>
                    ) : view === "trend" ? (
                      <div className="mt-4">
                        <TrendTab params={scoped} update={update} completeMax={completeMax} />
                      </div>
                    ) : view === "age" ? (
                      <div className="mt-4">
                        <AgeTab params={scoped} update={update} />
                      </div>
                    ) : view === "journals" ? (
                      <div className="mt-4">
                        <JournalsTab
                          params={scoped}
                          update={update}
                          provisional={
                            summary.data ? !summary.data.coverage.backfill_complete : true
                          }
                        />
                      </div>
                    ) : view === "works" ? (
                      <div className="mt-4">
                        <WorksTab params={scoped} update={update} />
                      </div>
                    ) : view === "citing" ? (
                      <div className="mt-4">
                        <CitingTab params={scoped} update={update} />
                      </div>
                    ) : (
                      <div className="mt-4">
                        <CocitationTab params={scoped} update={update} />
                      </div>
                    )}
                  </TabPanel>
                </Tabs>
              ) : params.tab === "openaccess" ? (
                <OaView params={scoped} update={update} completeMax={completeMax} />
              ) : params.tab === "units" ? (
                <UnitsView
                  params={scoped}
                  update={update}
                  facets={summary.data?.facets}
                  unitCoverage={summary.data?.unit_coverage ?? null}
                  provisional={summary.data ? !summary.data.coverage.backfill_complete : true}
                />
              ) : params.tab === "overview" ? (
                <OverviewView
                  params={scoped}
                  update={update}
                  summary={summary.data}
                  completeMax={completeMax}
                />
              ) : params.tab === "gaps" ? (
                <GapsView params={scoped} update={update} summary={summary.data} />
              ) : params.tab === "agreements" ? (
                <AgreementsView params={scoped} update={update} completeMax={completeMax} />
              ) : // The units view covers the remaining tab; this branch is a
              // type guard, not a placeholder.
              null}

              <div className="mt-6">
                <CitedSources />
              </div>
            </FilterLayout>
          </TabPanel>
        </Tabs>
      )}
    </div>
  );
}

export default function CitedPageClient() {
  return (
    <React.Suspense fallback={null}>
      <CitedPageInner />
    </React.Suspense>
  );
}
