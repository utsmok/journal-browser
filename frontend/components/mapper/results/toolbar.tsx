"use client";

/**
 * The results toolbar: view switcher, state tabs with counts, sort, text
 * filter, the filters menu and the active filter chips. The active view
 * gets one sentence of method underneath.
 */
import {
  ChartColumn,
  ChartGantt,
  ChevronDown,
  ChevronUp,
  Filter,
  LayoutGrid,
  List,
  Network,
  Search,
  Table2,
  X,
} from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { Menu, MenuCheck } from "@/components/mapper/results/menu";
import { Input } from "@/components/ui/input";
import { buttonVariants } from "@/components/ui/button";
import { formatInt } from "@/lib/format";
import {
  RESULT_VIEWS,
  SEARCH_METHODS,
  SORT_KEYS,
  useResultsView,
  type ResultViewId,
  type SortKey,
} from "@/lib/mapper/results";
import { cn } from "@/lib/utils";

const VIEW_ICONS: Record<ResultViewId, typeof List> = {
  list: List,
  table: Table2,
  network: Network,
  clusters: LayoutGrid,
  timeline: ChartGantt,
  overview: ChartColumn,
};

const STATE_TABS = [
  ["open", "state.open"],
  ["seeds", "state.seeds"],
  ["kept", "state.kept"],
  ["excluded", "state.excluded"],
  ["all", "state.all"],
] as const;

function PanelLabel({ children }: { children: React.ReactNode }) {
  return <p className="mb-1 text-xs font-semibold text-[var(--muted-foreground)]">{children}</p>;
}

export default function Toolbar() {
  const t = useTranslations("mapperResults");
  const { data, filters, setFilters, resetFilters, sort, descending, setSort, view, setView } =
    useResultsView();

  const counts = data?.counts;
  const stateCounts: Record<string, number | undefined> = {
    open: counts?.candidates,
    seeds: counts?.seeds,
    kept: counts?.kept,
    excluded: counts?.excluded,
    all: data?.results.length,
  };
  const clusters = data?.clusters ?? [];

  const typeOptions = React.useMemo(() => {
    const by = new Map<string, number>();
    for (const row of data?.results ?? []) {
      if (row.type) by.set(row.type, (by.get(row.type) ?? 0) + 1);
    }
    return [...by.keys()];
  }, [data]);

  const venueOptions = React.useMemo(() => {
    const by = new Map<string, number>();
    for (const row of data?.results ?? []) {
      if (row.venue) by.set(row.venue, (by.get(row.venue) ?? 0) + 1);
    }
    return [...by.entries()]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 20)
      .map(([venue]) => venue);
  }, [data]);

  const toggleIn = <T,>(list: T[], value: T): T[] =>
    list.includes(value) ? list.filter((x) => x !== value) : [...list, value];

  const chips: { key: string; value: string; clear: () => void }[] = [
    ...filters.methods.map((m) => ({
      key: `method:${m}`,
      value: t(`methods.${m}`),
      clear: () => setFilters({ methods: filters.methods.filter((x) => x !== m) }),
    })),
    ...filters.clusters.map((id) => ({
      key: `cluster:${id}`,
      value: clusters.find((c) => c.id === id)?.label ?? `#${id}`,
      clear: () => setFilters({ clusters: filters.clusters.filter((x) => x !== id) }),
    })),
    ...filters.types.map((type) => ({
      key: `type:${type}`,
      value: type,
      clear: () => setFilters({ types: filters.types.filter((x) => x !== type) }),
    })),
    ...filters.venues.map((venue) => ({
      key: `venue:${venue}`,
      value: venue,
      clear: () => setFilters({ venues: filters.venues.filter((x) => x !== venue) }),
    })),
  ];
  if (filters.yearFrom !== null || filters.yearTo !== null) {
    chips.push({
      key: "years",
      value: `${filters.yearFrom ?? ""}–${filters.yearTo ?? ""}`,
      clear: () => setFilters({ yearFrom: null, yearTo: null }),
    });
  }
  if (filters.onlyNew) {
    chips.push({
      key: "new",
      value: t("filters.onlyNew"),
      clear: () => setFilters({ onlyNew: false }),
    });
  }
  if (filters.text.trim()) {
    chips.push({
      key: "text",
      value: filters.text.trim(),
      clear: () => setFilters({ text: "" }),
    });
  }

  return (
    <div>
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex flex-wrap items-center rounded-[var(--radius)] border border-[var(--border)]">
          {RESULT_VIEWS.map((id, index) => {
            const Icon = VIEW_ICONS[id];
            return (
              <button
                key={id}
                type="button"
                aria-pressed={view === id}
                onClick={() => setView(id)}
                className={cn(
                  "inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium",
                  index > 0 && "border-l border-[var(--border)]",
                  view === id
                    ? "bg-[var(--brand-tint-bg)] text-[var(--foreground)]"
                    : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]",
                )}
              >
                <Icon aria-hidden className="size-3.5" />
                {t(`views.${id}`)}
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center rounded-[var(--radius)] border border-[var(--border)]">
          {STATE_TABS.map(([id, labelKey], index) => (
            <button
              key={id}
              type="button"
              aria-pressed={filters.state === id}
              onClick={() => setFilters({ state: id })}
              className={cn(
                "inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-medium",
                index > 0 && "border-l border-[var(--border)]",
                filters.state === id
                  ? "bg-[var(--brand-tint-bg)] text-[var(--foreground)]"
                  : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]",
              )}
            >
              {t(labelKey)}
              {stateCounts[id] !== undefined && (
                <span className="tabular-nums opacity-70">{stateCounts[id]}</span>
              )}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-1">
          <label htmlFor="results-sort" className="text-xs text-[var(--muted-foreground)]">
            {t("sort.label")}
          </label>
          <select
            id="results-sort"
            value={sort}
            onChange={(e) => setSort(e.target.value as SortKey, descending)}
            className="rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1.5 text-sm"
          >
            {SORT_KEYS.map((key) => (
              <option key={key} value={key}>
                {t(`sort.${key}`)}
              </option>
            ))}
          </select>
          <button
            type="button"
            aria-label={descending ? t("sort.turnDescending") : t("sort.turnAscending")}
            title={descending ? t("sort.turnDescending") : t("sort.turnAscending")}
            onClick={() => setSort(sort, !descending)}
            className="rounded-[var(--radius)] border border-[var(--border)] p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
          >
            {descending ? (
              <ChevronDown aria-hidden className="size-3.5" />
            ) : (
              <ChevronUp aria-hidden className="size-3.5" />
            )}
          </button>
        </div>

        <div className="relative min-w-44 flex-1 sm:max-w-72">
          <Search
            aria-hidden
            className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-[var(--muted-foreground)]"
          />
          <Input
            id="results-text-filter"
            type="search"
            value={filters.text}
            onChange={(e) => setFilters({ text: e.target.value })}
            placeholder={t("filters.text")}
            className="pl-7"
          />
        </div>

        <Menu
          label={t("filters.button")}
          panelClassName="w-72"
          triggerClassName={cn(buttonVariants({ variant: "outline", size: "sm" }), "gap-1.5")}
          panel={() => (
            <div className="grid gap-3">
              <div>
                <PanelLabel>{t("filters.methods")}</PanelLabel>
                {SEARCH_METHODS.map((m) => (
                  <MenuCheck
                    key={m}
                    checked={filters.methods.includes(m)}
                    onChange={() => setFilters({ methods: toggleIn(filters.methods, m) })}
                  >
                    {t(`methods.${m}`)}
                  </MenuCheck>
                ))}
              </div>
              {clusters.length > 0 && (
                <div>
                  <PanelLabel>{t("filters.clusters")}</PanelLabel>
                  {clusters.map((c) => (
                    <MenuCheck
                      key={c.id}
                      checked={filters.clusters.includes(c.id)}
                      onChange={() => setFilters({ clusters: toggleIn(filters.clusters, c.id) })}
                    >
                      {c.label} ({formatInt(c.size)})
                    </MenuCheck>
                  ))}
                </div>
              )}
              <div>
                <PanelLabel>{t("filters.years")}</PanelLabel>
                <div className="flex items-center gap-2">
                  <input
                    type="number"
                    inputMode="numeric"
                    aria-label={t("filters.yearFrom")}
                    value={filters.yearFrom ?? ""}
                    onChange={(e) =>
                      setFilters({
                        yearFrom: yearValue(e.target.value),
                      })
                    }
                    className="w-20 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1 text-sm"
                  />
                  <span aria-hidden>–</span>
                  <input
                    type="number"
                    inputMode="numeric"
                    aria-label={t("filters.yearTo")}
                    value={filters.yearTo ?? ""}
                    onChange={(e) => setFilters({ yearTo: yearValue(e.target.value) })}
                    className="w-20 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1 text-sm"
                  />
                </div>
              </div>
              {typeOptions.length > 0 && (
                <div>
                  <PanelLabel>{t("filters.types")}</PanelLabel>
                  {typeOptions.map((type) => (
                    <MenuCheck
                      key={type}
                      checked={filters.types.includes(type)}
                      onChange={() => setFilters({ types: toggleIn(filters.types, type) })}
                    >
                      {type}
                    </MenuCheck>
                  ))}
                </div>
              )}
              {venueOptions.length > 0 && (
                <div>
                  <PanelLabel>{t("filters.venues")}</PanelLabel>
                  {venueOptions.map((venue) => (
                    <MenuCheck
                      key={venue}
                      checked={filters.venues.includes(venue)}
                      onChange={() => setFilters({ venues: toggleIn(filters.venues, venue) })}
                    >
                      {venue}
                    </MenuCheck>
                  ))}
                </div>
              )}
              <MenuCheck
                checked={filters.onlyNew}
                onChange={() => setFilters({ onlyNew: !filters.onlyNew })}
              >
                {t("filters.onlyNew")}
              </MenuCheck>
              <button
                type="button"
                onClick={() => resetFilters()}
                className="justify-self-start text-xs text-[var(--primary-text)] underline-offset-2 hover:underline"
              >
                {t("filters.clear")}
              </button>
            </div>
          )}
        >
          <Filter aria-hidden className="size-3.5" />
          {t("filters.button")}
        </Menu>
      </div>

      {chips.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          {chips.map((chip) => (
            <span
              key={chip.key}
              className="inline-flex items-center gap-1 rounded-full bg-[var(--muted)] px-2.5 py-0.5 text-xs text-[var(--foreground)]"
            >
              {chip.value}
              <button
                type="button"
                aria-label={t("filters.remove", { value: chip.value })}
                onClick={chip.clear}
                className="rounded-full p-0.5 hover:bg-[var(--border)]"
              >
                <X aria-hidden className="size-3" />
              </button>
            </span>
          ))}
          <button
            type="button"
            onClick={resetFilters}
            className="text-xs text-[var(--primary-text)] underline-offset-2 hover:underline"
          >
            {t("filters.clearAll")}
          </button>
        </div>
      )}

      <p className="mt-1.5 text-xs text-[var(--muted-foreground)]">{t(`viewSentence.${view}`)}</p>
    </div>
  );
}

function yearValue(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const year = Number(trimmed);
  return Number.isFinite(year) ? Math.trunc(year) : null;
}
