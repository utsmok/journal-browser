"use client";

import { Loader2 } from "lucide-react";
import { useTranslations } from "next-intl";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import * as React from "react";

import { ActiveFiltersBar, type ActiveFilterChip } from "@/components/active-filters-bar";
import { DirectoryPager } from "@/components/directory-pager";
import { FilterLayout } from "@/components/filter-layout";
import {
  FacetGroupList,
  hasVisibleGroups,
  type FacetGroupDef,
  type FacetValue,
} from "@/components/filter-panel";
import { rememberDirectoryUrl } from "@/components/journal/section-nav";
import { LoadingBar } from "@/components/loading-bar";
import { PageTabs } from "@/components/page-tabs";
import { SortHead } from "@/components/search/sort-head";
import { ListSkeletonRows } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Hint } from "@/components/ui/hint";
import { Input } from "@/components/ui/input";
import { TabPanel, Tabs } from "@/components/ui/tabs";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useOrgUnits } from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import { useSearchShortcut } from "@/hooks/use-search-shortcut";
import { useSiteMeta } from "@/hooks/use-site-meta";
import { useYearRange } from "@/hooks/use-year-filter";
import {
  encodeNamePath,
  errorMessage,
  type OrgUnitItem,
  type OrgUnitLevel,
  type OrgUnitSearchSort,
} from "@/lib/api";
import { formatEur } from "@/lib/format";
import { ORGUNIT_COLUMN_SORTS } from "@/lib/search-config";
import { patchSearchParams } from "@/lib/url-params";

import { orgUnitDirectoryParams } from "./params";

const SEARCH_INPUT_ID = "orgunit-search";

/** Works-bucket facet value → message key for its label. */
const WORKS_BUCKET_KEYS: Record<string, string> = {
  "1-4": "list.works1to4",
  "5-19": "list.works5to19",
  "20-49": "list.works20to49",
  "50+": "list.works50plus",
};

/** Matches the journal page's sort-select styling. */
const SELECT_CLASS =
  "h-9 w-full rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 min-[768px]:w-auto focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2";

/** Top N buckets of a facet record, with active values kept visible. */
function facetValues(
  counts: Record<string, number> | undefined,
  active: string[],
  limit = 8,
): FacetValue[] {
  const list: FacetValue[] = Object.entries(counts ?? {})
    .sort((a, b) => b[1] - a[1])
    .slice(0, limit)
    .map(([value, count]) => ({ value, count }));
  for (const value of active) if (!list.some((v) => v.value === value)) list.unshift({ value });
  return list;
}

/** Deal-covered works as "12 (18%)"; the share needs a nonzero denominator. */
function DealWorksCell({ unit }: { unit: OrgUnitItem }) {
  const t = useTranslations("orgunits");
  const share = unit.n_works > 0 ? Math.round((unit.deal_works / unit.n_works) * 100) : 0;
  return (
    <span className="tabular-nums">
      <Hint content={t("tooltips.dealWorks")}>
        {unit.deal_works.toLocaleString("en")}
        {unit.n_works > 0 && <span className="text-[var(--muted-foreground)]"> ({share}%)</span>}
      </Hint>
    </span>
  );
}

export default function OrgUnitSearchPage() {
  // useSearchParams needs a Suspense boundary during prerender.
  return (
    <React.Suspense fallback={null}>
      <OrgUnitsView />
    </React.Suspense>
  );
}

function OrgUnitsView() {
  const t = useTranslations("orgunits");
  const tc = useTranslations("common");
  const inst = useInstitution();
  const site = useSiteMeta();
  const sp = useSearchParams();
  const pathname = usePathname();
  const { year_from, year_to } = useYearRange();
  useSearchShortcut(SEARCH_INPUT_ID);

  // URL → state mapping lives in params.ts, shared with the server page, so
  // the seeded React Query key matches this first render exactly. The year
  // lens is context state (header control): it scopes the counts, not the
  // URL.
  const { q, level, faculty, works, usesDeals, sort, dir, pageSize, offset, request } =
    orgUnitDirectoryParams(sp, { year_from, year_to });
  const [input, setInput] = React.useState(q);
  const lastCommittedQ = React.useRef(q);
  const anyFilter = faculty.length > 0 || works.length > 0 || usesDeals;

  const setParams = React.useCallback(
    (patch: Record<string, string | undefined>) => {
      // Any query, filter, sort, or page-size change restarts at page 1;
      // only the pager itself touches offset directly.
      patchSearchParams(pathname, patch, { drop: "offset" in patch ? [] : ["offset"] });
    },
    [pathname],
  );

  const update = React.useCallback(
    (value: string) => {
      lastCommittedQ.current = value;
      setParams({ q: value || undefined });
    },
    [setParams],
  );

  // Live search with debounce; keep the input in sync with back/forward nav.
  React.useEffect(() => {
    if (q !== lastCommittedQ.current) {
      lastCommittedQ.current = q;
      setInput(q);
    }
  }, [q]);
  React.useEffect(() => {
    const t = setTimeout(() => {
      if (input !== q) update(input);
    }, 250);
    return () => clearTimeout(t);
  }, [input, q, update]);

  const yearsKey = `${year_from ?? ""}-${year_to ?? ""}`;
  const prevYearsKey = React.useRef(yearsKey);
  React.useEffect(() => {
    if (prevYearsKey.current === yearsKey) return;
    prevYearsKey.current = yearsKey;
    if (offset > 0) setParams({ offset: undefined });
  }, [yearsKey, offset, setParams]);

  React.useEffect(() => {
    const qs = sp.toString();
    rememberDirectoryUrl("jb-last-orgunits", qs ? `${pathname}?${qs}` : pathname);
  }, [pathname, sp]);

  const { data, isPending, isFetching, isError, error, refetch } = useOrgUnits(request);

  const rows = data?.items ?? [];
  // Hide the APC column when no unit has APC data (e.g. ut); otherwise it
  // reads as a column of broken dashes.
  const showApc = rows.some((u) => u.apc_n > 0);
  const facets = data?.facets;

  // Pager math; total is the unpaginated filtered count.
  const total = data?.total ?? 0;

  const toggleFacet = (key: string, value: string) => {
    if (key === "faculty") {
      const next = faculty.includes(value)
        ? faculty.filter((v) => v !== value)
        : [...faculty, value];
      setParams({ faculty: next.join("|") || undefined });
      return;
    }
    if (key === "works") {
      const next = works.includes(value) ? works.filter((v) => v !== value) : [...works, value];
      setParams({ works: next.join("|") || undefined });
      return;
    }
    if (key === "uses_deals") {
      setParams({ uses_deals: usesDeals ? undefined : "true" });
    }
  };

  const clearFilters = () => {
    lastCommittedQ.current = "";
    setInput("");
    setParams({ q: undefined, faculty: undefined, works: undefined, uses_deals: undefined });
  };

  // Tri-state column sort: natural → reversed → off (journal-table
  // convention). Off removes both params so the backend default applies
  // (relevance with a query, works high→low without).
  const cycleSort = (columnId: string) => {
    const spec = ORGUNIT_COLUMN_SORTS[columnId];
    if (!spec) return;
    if (sort !== spec.key) {
      setParams({ sort: spec.key, dir: spec.natural });
      return;
    }
    const atNatural = (dir ?? spec.natural) === spec.natural;
    setParams(
      atNatural
        ? { sort: spec.key, dir: spec.natural === "asc" ? "desc" : "asc" }
        : { sort: undefined, dir: undefined },
    );
  };
  const sortHeadState = { sort, dir, cycleSort, specs: ORGUNIT_COLUMN_SORTS };
  const ariaSortFor = (columnId: string): "ascending" | "descending" | undefined => {
    const spec = ORGUNIT_COLUMN_SORTS[columnId];
    if (!spec || sort !== spec.key) return undefined;
    return (dir ?? spec.natural) === "asc" ? "ascending" : "descending";
  };

  const groups: FacetGroupDef[] = [
    ...(level === "group"
      ? [
          {
            key: "faculty",
            label: t("columns.faculty"),
            defaultOpen: true,
            searchable: true,
            initialVisible: 8,
            values: facetValues(facets?.faculty, faculty, 30),
            activeValues: faculty,
          },
        ]
      : []),
    {
      key: "works",
      label: t("list.filter.publications"),
      defaultOpen: true,
      // Before the facets arrive, the four known buckets render with a
      // pending count instead of the group disappearing.
      values: (facets?.size !== undefined
        ? facetValues(facets.size, works)
        : Object.keys(WORKS_BUCKET_KEYS).map((value) => ({ value }))
      ).map((v) => ({
        ...v,
        label: WORKS_BUCKET_KEYS[v.value] ? t(WORKS_BUCKET_KEYS[v.value]) : v.value,
      })),
      activeValues: works,
    },
    // The backend only accepts uses_deals=true, so the "no" bucket is not
    // offered as a filter; the count is absent until facets load.
    {
      key: "uses_deals",
      label: t("list.filter.deal"),
      defaultOpen: true,
      values: [{ value: "yes", label: t("list.filter.usesDeals"), count: facets?.uses_deals?.yes }],
      activeValues: usesDeals ? ["yes"] : [],
    },
  ];

  const filterChips: ActiveFilterChip[] = [
    ...(q
      ? [
          {
            id: "q",
            label: tc("activeFilters.searchChip", { query: q }),
            onRemove: () => {
              lastCommittedQ.current = "";
              setInput("");
              setParams({ q: undefined });
            },
          },
        ]
      : []),
    ...faculty.map((v) => ({
      id: `faculty:${v}`,
      label: `${t("columns.faculty")}: ${v}`,
      onRemove: () => toggleFacet("faculty", v),
    })),
    ...works.map((v) => ({
      id: `works:${v}`,
      label: `${t("list.filter.publications")}: ${
        WORKS_BUCKET_KEYS[v] ? t(WORKS_BUCKET_KEYS[v]) : v
      }`,
      onRemove: () => toggleFacet("works", v),
    })),
    ...(usesDeals
      ? [
          {
            id: "uses_deals",
            label: `${t("list.filter.deal")}: ${t("list.filter.usesDeals")}`,
            onRemove: () => toggleFacet("uses_deals", "yes"),
          },
        ]
      : []),
  ];

  const unitHref = (unit: { level: OrgUnitLevel; name: string }) =>
    `/${inst}/orgunit/${unit.level}/${encodeNamePath(unit.name)}`;

  const handleLevelChange = (next: OrgUnitLevel) =>
    setParams({ level: next === "faculty" ? undefined : next, faculty: undefined });

  return (
    <div className="mx-auto max-w-screen-2xl px-4 py-10">
      <Tabs value={level} onValueChange={handleLevelChange}>
        <header>
          <h1 className="mb-2 text-3xl font-bold text-balance">{t("list.title")}</h1>
          <p className="mb-4 max-w-2xl text-sm text-[var(--muted-foreground)]">
            {t("list.intro", { institution: site.name })}
          </p>
          <PageTabs
            ariaLabel={t("list.levelLabel")}
            value={level}
            onChange={handleLevelChange}
            items={[
              { value: "faculty", label: t("list.levelToggle.faculty") },
              { value: "group", label: t("list.levelToggle.group") },
              { value: "institute", label: t("list.levelToggle.institute") },
            ]}
            className="mb-5"
          />
        </header>

        <TabPanel value={level}>
          <form
            className="mb-6 flex max-w-2xl gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              update(input);
            }}
          >
            <div className="relative flex-1">
              <Input
                id={SEARCH_INPUT_ID}
                value={input}
                onChange={(event) => setInput(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Escape") event.currentTarget.blur();
                }}
                placeholder={t(`list.search.${level}`)}
                aria-label={t(`list.search.${level}`)}
              />
              {input === "" && (
                <kbd
                  aria-hidden
                  className="pointer-events-none absolute right-2.5 top-1/2 hidden -translate-y-1/2 rounded border border-[var(--border)] bg-[var(--muted)] px-1.5 py-0.5 text-[11px] text-[var(--muted-foreground)] [@media(hover:hover)_and_(pointer:fine)]:block"
                >
                  /
                </kbd>
              )}
            </div>
            <Button type="submit">{t("list.search.action")}</Button>
          </form>

          <FilterLayout
            filters={
              <FacetGroupList
                groups={groups}
                onToggle={toggleFacet}
                loading={isPending}
                updating={isFetching && !isPending}
              />
            }
            activeCount={filterChips.length}
            onReset={clearFilters}
            resetTitle={t("list.resetFiltersTitle")}
            updating={isFetching && !isPending}
            disabled={!hasVisibleGroups(groups, isPending)}
          >
            <ActiveFiltersBar
              chips={filterChips}
              onClearAll={clearFilters}
              ariaLabel={tc("activeFilters.label")}
              clearLabel={tc("activeFilters.clearAll")}
              removeAriaPrefix={tc("activeFilters.remove")}
            />

            <Card className="relative overflow-hidden">
              <LoadingBar active={isFetching} />
              <CardContent className="pt-5">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] pb-3">
                  <p className="inline-flex items-center gap-1.5 text-sm text-[var(--muted-foreground)]">
                    {/* Announce only settled counts: while a fetch runs the live
                    region keeps its previous text, so typing never chatters. */}
                    <span aria-live="polite">
                      {data
                        ? `${t(`counts.${level}`, { count: data.total })}${q ? ` ${t("list.matching", { query: q })}` : ""}`
                        : ""}
                    </span>
                    {isFetching && data ? (
                      <span className="inline-flex items-center gap-1">
                        <Loader2 aria-hidden className="size-3 animate-spin" />
                        {t("list.updating")}
                      </span>
                    ) : null}
                  </p>
                  <div className="flex min-w-0 flex-col items-start gap-1 text-sm min-[768px]:flex-row min-[768px]:items-center min-[768px]:gap-2">
                    <label
                      htmlFor="orgunit-sort"
                      className="whitespace-nowrap text-xs text-[var(--muted-foreground)]"
                    >
                      {t("list.sortBy")}
                    </label>
                    <select
                      id="orgunit-sort"
                      title={t("list.sortOrderTitle")}
                      value={sort ?? "default"}
                      onChange={(event) =>
                        setParams({
                          sort: event.target.value === "default" ? undefined : event.target.value,
                          // A sort change invalidates the old direction: keeping
                          // `dir` would flip the freshly chosen label.
                          dir: undefined,
                        })
                      }
                      className={SELECT_CLASS}
                    >
                      {/* The backend default is relevance with a query, works count
                      without; say so instead of guessing one label. */}
                      <option value="default">
                        {q ? t("list.sort.relevance") : t("list.sort.works")}
                      </option>
                      {(
                        [
                          ["name", t("list.sort.name")],
                          ["authors", t("list.sort.authors")],
                          ["works", t("list.sort.works")],
                          ["deal_works", t("list.sort.dealWorks")],
                        ] as [OrgUnitSearchSort, string][]
                      ).map(([value, label]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {isError ? (
                  <div className="py-10 text-center">
                    <p className="text-[var(--destructive)]">{errorMessage(tc, error)}</p>
                    <Button variant="outline" size="sm" className="mt-3" onClick={() => refetch()}>
                      {t("list.retry")}
                    </Button>
                  </div>
                ) : isPending ? (
                  <ListSkeletonRows rows={8} />
                ) : rows.length === 0 ? (
                  <div className="py-10 text-center text-[var(--muted-foreground)]">
                    {q && !anyFilter ? (
                      // Faculties/groups/institutes are separate rosters; a
                      // query that misses here (philosophy is a group, not a
                      // faculty) may still match the other levels.
                      <>
                        <>{t(`list.emptyQuery.${level}`, { query: q })}</>
                        <div className="mx-auto mt-4 max-w-md space-y-3 text-start">
                          <p>{t("list.crossLevelHint")}</p>
                          {(["faculty", "group", "institute"] as const)
                            .filter((l) => l !== level)
                            .map((l) => (
                              <CrossLevelMatches key={l} inst={inst} q={q} level={l} />
                            ))}
                        </div>
                      </>
                    ) : !anyFilter ? (
                      // Unfiltered empty: for an institution whose orgunit
                      // corpus was never harvested (e.g. rug) this is a data
                      // gap, not a filter problem.
                      <>
                        {t("list.emptyNoData", {
                          institution: site.name || t("list.institutionFallback"),
                        })}
                      </>
                    ) : (
                      <>
                        {t(`list.emptyFiltered.${level}`)}
                        <div className="mt-3">
                          <Button variant="outline" size="sm" onClick={clearFilters}>
                            {t("list.clearFilters")}
                          </Button>
                        </div>
                      </>
                    )}
                  </div>
                ) : (
                  <>
                    {/* Stacked cards on narrow viewports: seven columns would
                    push the counts off-screen behind horizontal scrolling. */}
                    <ul
                      className={
                        isFetching
                          ? "opacity-60 transition-opacity duration-150 md:hidden"
                          : "transition-opacity duration-150 md:hidden"
                      }
                      aria-label={t("list.resultsListLabel")}
                    >
                      {rows.map((u) => (
                        <li
                          key={`${u.level}:${u.name}`}
                          className="border-b border-[var(--border)] py-3 first:pt-0 last:border-0 last:pb-0"
                        >
                          <Link
                            href={unitHref(u)}
                            className="inline-flex min-h-11 items-center font-medium text-[var(--foreground)] underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
                          >
                            {u.name}
                          </Link>
                          <div className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                            {u.faculty || "—"}
                          </div>
                          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs tabular-nums text-[var(--muted-foreground)]">
                            <span>{t("counts.author", { count: u.n_authors })}</span>
                            <span>{t("counts.work", { count: u.n_works })}</span>
                            {u.deal_works > 0 && (
                              <span>{t("counts.dealWork", { count: u.deal_works })}</span>
                            )}
                            {u.apc_n > 0 && (
                              <span>
                                {t("list.mobileApc", { euro: formatEur(u.apc_euro_total) })}
                              </span>
                            )}
                          </div>
                          {u.topics.length > 0 && (
                            <div className="mt-1 text-xs text-[var(--muted-foreground)]">
                              {u.topics
                                .slice(0, 2)
                                .map((topic) => topic.name)
                                .join(" · ")}
                            </div>
                          )}
                        </li>
                      ))}
                    </ul>
                    <div
                      className={
                        isFetching
                          ? "hidden opacity-60 transition-opacity duration-150 md:block"
                          : "hidden transition-opacity duration-150 md:block"
                      }
                    >
                      <Table>
                        <caption className="sr-only">{t("list.tableCaption")}</caption>
                        <TableHeader>
                          <TableRow>
                            <TableHead aria-sort={ariaSortFor("name")}>
                              <SortHead
                                columnId="name"
                                label={t("columns.name")}
                                state={sortHeadState}
                              />
                            </TableHead>
                            {level === "group" && <TableHead>{t("columns.faculty")}</TableHead>}
                            <TableHead className="text-right" aria-sort={ariaSortFor("authors")}>
                              <SortHead
                                columnId="authors"
                                label={t("columns.authors")}
                                state={sortHeadState}
                              />
                            </TableHead>
                            <TableHead className="text-right" aria-sort={ariaSortFor("works")}>
                              <SortHead
                                columnId="works"
                                label={t("columns.works")}
                                state={sortHeadState}
                              />
                            </TableHead>
                            <TableHead className="text-right" aria-sort={ariaSortFor("deal_works")}>
                              <SortHead
                                columnId="deal_works"
                                label={t("columns.dealWorks")}
                                state={sortHeadState}
                              />
                            </TableHead>
                            {showApc && (
                              <TableHead className="text-right">{t("columns.apc")}</TableHead>
                            )}
                            <TableHead>{t("columns.topics")}</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {rows.map((u) => (
                            <TableRow key={`${u.level}:${u.name}`}>
                              <TableCell className="font-medium">
                                <Link
                                  href={unitHref(u)}
                                  className="underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
                                >
                                  <span className="line-clamp-2" title={u.name}>
                                    {u.name}
                                  </span>
                                </Link>
                              </TableCell>
                              {level === "group" && (
                                <TableCell>
                                  <span
                                    className="block max-w-44 truncate"
                                    title={u.faculty ?? undefined}
                                  >
                                    {u.faculty || (
                                      <span className="text-[var(--muted-foreground)]">—</span>
                                    )}
                                  </span>
                                </TableCell>
                              )}
                              <TableCell className="text-right tabular-nums">
                                {u.n_authors.toLocaleString("en")}
                              </TableCell>
                              <TableCell className="text-right tabular-nums">
                                {u.n_works.toLocaleString("en")}
                              </TableCell>
                              <TableCell className="text-right">
                                <DealWorksCell unit={u} />
                              </TableCell>
                              {showApc && (
                                <TableCell className="whitespace-nowrap text-right tabular-nums">
                                  {u.apc_n > 0 ? (
                                    <span>
                                      <Hint content={t("tooltips.apc", { count: u.apc_n })}>
                                        {formatEur(u.apc_euro_total)} €{" "}
                                        <span className="text-[var(--muted-foreground)]">
                                          ({u.apc_n})
                                        </span>
                                      </Hint>
                                    </span>
                                  ) : (
                                    <span className="text-[var(--muted-foreground)]">—</span>
                                  )}
                                </TableCell>
                              )}
                              <TableCell>
                                {u.topics.length > 0 ? (
                                  <span
                                    className="block max-w-40 truncate"
                                    title={u.topics
                                      .slice(0, 2)
                                      .map((topic) => `${topic.name} (${Math.round(topic.n)})`)
                                      .join(" · ")}
                                  >
                                    {u.topics
                                      .slice(0, 2)
                                      .map((topic) => topic.name)
                                      .join(" · ")}
                                  </span>
                                ) : (
                                  <span className="text-[var(--muted-foreground)]">—</span>
                                )}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                    <DirectoryPager
                      offset={offset}
                      shown={rows.length}
                      total={total}
                      limit={pageSize}
                      onOffset={(nextOffset) =>
                        setParams({ offset: nextOffset > 0 ? String(nextOffset) : undefined })
                      }
                      onLimit={(nextLimit) =>
                        setParams({ limit: nextLimit === 50 ? undefined : String(nextLimit) })
                      }
                      perPageLabel={t("list.perPage")}
                      prevLabel={t("list.pager.prev")}
                      nextLabel={t("list.pager.next")}
                      isFetching={isFetching}
                    />
                  </>
                )}
              </CardContent>
            </Card>
          </FilterLayout>
        </TabPanel>
      </Tabs>
    </div>
  );
}

/** Other-level matches for an empty q search: one query per level,
 * rendered only when that level has hits (philosophy is a research
 * group, not a faculty). */
function CrossLevelMatches({ inst, q, level }: { inst: string; q: string; level: OrgUnitLevel }) {
  const t = useTranslations("orgunits");
  const { year_from, year_to } = useYearRange();
  const { data } = useOrgUnits({ level, q, include_facets: false, limit: 3, year_from, year_to });
  if (!data || data.total === 0) return null;
  return (
    <div>
      <p className="text-sm">
        {t("list.levelToggle." + level)} ({data.total})
      </p>
      <ul className="mt-1 space-y-1 text-sm">
        {data.items.map((unit) => (
          <li key={unit.name}>
            <Link
              className="inline-flex min-h-11 items-center underline decoration-[var(--border)] underline-offset-2 hover:decoration-[var(--muted-foreground)] min-[1024px]:min-h-0"
              href={`/${inst}/orgunit/${level}/${encodeNamePath(unit.name)}`}
            >
              {unit.name}
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
