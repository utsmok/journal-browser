"use client";

import { ChevronDown } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import type { components } from "@/lib/api-types";
import { type CitedMultiKey, type CitedSearchParams } from "@/lib/api";

import {
  rangeEnd,
  type CitedParams,
  type UpdateCitedParams,
} from "@/components/cited/cited-params";
import {
  citedOaColor,
  type CitedOaGroup,
  needGroups,
  publisherRowLabel,
  selectClass,
  sourceTypeLabel,
  useCitedOaLabels,
} from "@/components/cited/shared";
import { workTypeLabel } from "@/lib/work-type";
import { FacetSearchInput } from "@/components/ui/facet-search-input";
import { InfoTip } from "@/components/ui/hint";

type CitedFacets = components["schemas"]["CitedFacets"];
type FacetCount = components["schemas"]["FacetCount"];

const INITIAL_VISIBLE = 10;

type Option = {
  value: string;
  label: string;
  count: number;
  swatch?: string;
};

type GroupDef = {
  key: CitedMultiKey;
  label: string;
  defaultOpen: boolean;
  searchable?: boolean;
  headerExtra?: React.ReactNode;
  activeValues: string[];
  values: Option[];
};

function toggleValue(current: string[] | undefined, value: string): string[] {
  const next = new Set(current ?? []);
  if (!next.delete(value)) next.add(value);
  return [...next];
}

const languageNames =
  typeof Intl !== "undefined" && typeof Intl.DisplayNames === "function"
    ? new Intl.DisplayNames(["en"], { type: "language" })
    : null;

const LICENCE_LABELS: Record<string, string> = {
  "cc-by": "CC BY",
  "cc-by-nc": "CC BY-NC",
  "cc-by-nc-nd": "CC BY-NC-ND",
  "cc-by-nd": "CC BY-ND",
  "cc-by-sa": "CC BY-SA",
  "cc-by-nc-sa": "CC BY-NC-SA",
  cc0: "CC0",
  "other-oa": "Other OA",
  "public-domain": "Public domain",
};

const WORK_TYPE_FALLBACKS: Record<string, string> = {
  conferenceobject: "Conference object",
  bookpart: "Book part",
};

function formatWorkType(tc: ReturnType<typeof useTranslations>, value: string): string {
  const mapped = workTypeLabel(tc, value);
  if (mapped && mapped !== value) return mapped;
  if (WORK_TYPE_FALLBACKS[value]) return WORK_TYPE_FALLBACKS[value];
  const spaced = value.replace(/-/g, " ");
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

export function languageLabel(code: string): string {
  // Facet codes come from the backend; an invalid language subtag must not
  // take the page down, so fall back to the raw code.
  try {
    return languageNames?.of(code) ?? code;
  } catch {
    return code;
  }
}

function FacetSection({
  group,
  onToggle,
  loading,
  updating,
}: {
  group: GroupDef;
  onToggle: (key: CitedMultiKey, value: string) => void;
  loading?: boolean;
  updating?: boolean;
}) {
  const t = useTranslations("cited");
  const tc = useTranslations("common");
  const [filter, setFilter] = React.useState("");
  const [expanded, setExpanded] = React.useState(false);

  const needle = filter.trim().toLowerCase();
  const filtered = needle
    ? group.values.filter(
        (v) => v.label.toLowerCase().includes(needle) || v.value.toLowerCase().includes(needle),
      )
    : group.values;

  // Keep active options visible even when collapsed to top N.
  const shown =
    needle || expanded || filtered.length <= INITIAL_VISIBLE
      ? filtered
      : [
          ...filtered.filter((v) => group.activeValues.includes(v.value)),
          ...filtered
            .filter((v) => !group.activeValues.includes(v.value))
            .slice(0, Math.max(0, INITIAL_VISIBLE - group.activeValues.length)),
        ];

  const hiddenCount = filtered.length - shown.length;
  const focus =
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2";
  const layout =
    "flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-xs transition-[colors,transform] duration-100 active:scale-[0.99]";

  return (
    <details open={group.defaultOpen} className="group" role="group" aria-label={group.label}>
      <summary
        className={`${focus} flex cursor-pointer select-none list-none items-center justify-between gap-2 rounded py-1.5 text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)] [&::-webkit-details-marker]:hidden`}
      >
        <span>{group.label}</span>
        <span className="flex items-center gap-1.5">
          {group.activeValues.length > 0 && (
            <span className="rounded bg-[var(--brand-tint-bg)] px-1.5 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--primary-text)]">
              {group.activeValues.length}
            </span>
          )}
          <ChevronDown
            aria-hidden
            className="size-3.5 shrink-0 transition-transform group-open:rotate-180"
          />
        </span>
      </summary>

      <div className="mt-1.5 space-y-1.5">
        {group.headerExtra}
        {group.searchable && group.values.length > INITIAL_VISIBLE && (
          <div className="space-y-1">
            <FacetSearchInput
              label={t("filters.search", { label: group.label.toLowerCase() })}
              placeholder={t("filters.search", { label: group.label.toLowerCase() })}
              value={filter}
              onChange={setFilter}
            />
            {group.values.length >= 200 && (
              <p className="text-[11px] text-[var(--muted-foreground)]">
                {t("filters.topCapNote", { count: group.values.length })}
              </p>
            )}
          </div>
        )}
        <div className="flex flex-col gap-1">
          {shown.map((opt) => {
            const active = group.activeValues.includes(opt.value);
            const cls = active
              ? `${layout} border border-[var(--brand-tint-border)] bg-[var(--brand-tint-bg)] font-medium text-[var(--primary-text)] ${focus}`
              : `${layout} border border-[var(--border)] bg-[var(--card)] text-[var(--muted-foreground)] hover:border-[var(--primary)] hover:text-[var(--foreground)] ${focus}`;
            return (
              <button
                key={opt.value}
                type="button"
                disabled={loading}
                aria-pressed={active}
                onClick={() => onToggle(group.key, opt.value)}
                className={cls}
              >
                <span className="flex min-w-0 items-center gap-1.5 text-left">
                  {opt.swatch && (
                    <span
                      aria-hidden
                      className="inline-block size-2.5 shrink-0 rounded-full"
                      style={{ backgroundColor: opt.swatch }}
                    />
                  )}
                  <span className="min-w-0 block truncate" title={opt.label}>
                    {opt.label}
                  </span>
                </span>
                <span
                  className={`shrink-0 tabular-nums transition-opacity duration-150 ${
                    updating ? "opacity-45" : "opacity-85"
                  }`}
                >
                  {opt.count.toLocaleString("en")}
                </span>
              </button>
            );
          })}
        </div>
        {!needle && (hiddenCount > 0 || (expanded && filtered.length > INITIAL_VISIBLE)) && (
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="text-xs font-medium text-[var(--primary-text)] underline-offset-2 hover:underline"
          >
            {expanded ? tc("list.showLess") : tc("list.showMore", { count: hiddenCount })}
          </button>
        )}
      </div>
    </details>
  );
}

/** Open-ended year or age range as two number inputs ("2019-" means from
 * 2019 on, "-2024" means up to 2024). */
/** Parse a range filter string matching the backend `_INT_RANGE` grammar
 * into `[from, to]` input values, handling single values and negative bounds. */
export function seedRange(v: string | undefined): [string, string] {
  if (!v) return ["", ""];
  const m = /^(?:(-?\d+)?-(-?\d+)?|(-?\d+))$/.exec(v.trim());
  if (!m) return ["", ""];
  if (m[3] !== undefined) return [m[3], m[3]];
  return [m[1] ?? "", m[2] ?? ""];
}

/** Validate and encode `[from, to]` range inputs. Returns `undefined` when
 * cleared, `null` when partial or inverted (`from > to`), or the wire string. */
export function buildRangeValue(
  nextFrom: string,
  nextTo: string,
  { year = false }: { year?: boolean } = {},
): string | undefined | null {
  const fRaw = nextFrom.trim();
  const tRaw = nextTo.trim();
  if (!fRaw && !tRaw) return undefined;
  const boundRe = year ? /^\d{4}$/ : /^-?\d+$/;
  if (fRaw && !boundRe.test(fRaw)) return null;
  if (tRaw && !boundRe.test(tRaw)) return null;
  const f = fRaw ? Number.parseInt(fRaw, 10) : undefined;
  const to2 = tRaw ? Number.parseInt(tRaw, 10) : undefined;
  if (f !== undefined && to2 !== undefined && f > to2) return null;
  if (f !== undefined && to2 !== undefined) return `${f}-${to2}`;
  if (f !== undefined) return `${f}-`;
  return `-${to2}`;
}

export function RangeControl({
  label,
  value,
  year = false,
  maxPlaceholder,
  onCommit,
}: {
  label: string;
  value: string | undefined;
  year?: boolean;
  /** Placeholder for the "to" input; defaults to the open horizon. */
  maxPlaceholder?: string;
  onCommit: (next: string | undefined) => void;
}) {
  const t = useTranslations("cited");
  const [from, setFrom] = React.useState(() => seedRange(value)[0]);
  const [to, setTo] = React.useState(() => seedRange(value)[1]);

  // Re-seed when the URL value changes (Back nav, clear filters).
  const last = React.useRef(value);
  React.useEffect(() => {
    if (value !== last.current) {
      last.current = value;
      const [nextFrom, nextTo] = seedRange(value);
      setFrom(nextFrom);
      setTo(nextTo);
    }
  }, [value]);

  const commit = (nextFrom: string, nextTo: string) => {
    const built = buildRangeValue(nextFrom, nextTo, { year });
    if (built !== null && built !== value) {
      onCommit(built);
    }
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      commit(from, to);
    }
  };

  const fNum = from.trim() ? Number(from) : undefined;
  const tNum = to.trim() ? Number(to) : undefined;
  const inverted =
    fNum !== undefined &&
    tNum !== undefined &&
    !Number.isNaN(fNum) &&
    !Number.isNaN(tNum) &&
    fNum > tNum;

  const input =
    "h-11 w-full min-w-0 rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 text-sm tabular-nums focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[960px]:h-9";
  return (
    <div className="space-y-1.5">
      <div className="grid grid-cols-2 gap-2">
        <label className="flex flex-col gap-1 text-[11px] text-[var(--muted-foreground)]">
          <span>{t("filters.from")}</span>
          <input
            type="number"
            aria-label={`${label}: ${t("filters.from")}`}
            placeholder={year ? "2015" : "0"}
            value={from}
            onChange={(e) => setFrom(e.target.value)}
            onBlur={(e) => commit(e.target.value, to)}
            onKeyDown={onKeyDown}
            className={input}
          />
        </label>
        <label className="flex flex-col gap-1 text-[11px] text-[var(--muted-foreground)]">
          <span>{t("filters.to")}</span>
          <input
            type="number"
            aria-label={`${label}: ${t("filters.to")}`}
            placeholder={maxPlaceholder ?? (year ? "2026" : "30")}
            value={to}
            onChange={(e) => setTo(e.target.value)}
            onBlur={(e) => commit(from, e.target.value)}
            onKeyDown={onKeyDown}
            className={input}
          />
        </label>
      </div>
      {inverted && (
        <p role="alert" className="text-[11px] text-[var(--destructive)]">
          {t("filters.rangeInvalid")}
        </p>
      )}
    </div>
  );
}

/** The needs-access definition switch: closed only, plus bronze, plus
 * green. Lives above the facet list so it stays reachable on phones. */
export function NeedSwitch({
  params,
  onChange,
}: {
  params: CitedParams;
  onChange: UpdateCitedParams;
}) {
  const t = useTranslations("cited");
  const groups = needGroups(params.filters.need);
  const value = groups.some((g) => g === "green")
    ? "green"
    : groups.some((g) => g === "bronze")
      ? "bronze"
      : "closed";
  const options: { key: "closed" | "bronze" | "green"; values?: string[] }[] = [
    { key: "closed" },
    { key: "bronze", values: ["closed", "bronze"] },
    { key: "green", values: ["closed", "bronze", "green"] },
  ];
  return (
    <div
      role="group"
      aria-label={t("need.label")}
      className="flex min-h-11 flex-wrap items-center gap-x-2 gap-y-1 px-1 min-[960px]:min-h-0"
    >
      <span className="text-xs font-medium text-[var(--muted-foreground)]">{t("need.label")}</span>
      <InfoTip label={t("need.label")} content={t("need.hint")} />
      <div className="flex max-w-full flex-wrap overflow-hidden rounded-[var(--radius)] border border-[var(--input)]">
        {options.map((opt) => (
          <button
            key={opt.key}
            type="button"
            aria-pressed={value === opt.key}
            onClick={() =>
              onChange({
                filters: { ...params.filters, need: opt.values },
              })
            }
            className={`min-h-11 px-2.5 py-2 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[960px]:min-h-0 min-[960px]:py-1 min-[960px]:text-xs ${
              value === opt.key
                ? "bg-[var(--secondary)] font-medium text-[var(--secondary-foreground)]"
                : "bg-[var(--card)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
            }`}
          >
            {t(`need.${opt.key}`)}
          </button>
        ))}
      </div>
    </div>
  );
}

/** Facet sidebar for the cited page: the API's facet dimensions plus the
 * year, age, corpus and licence controls that have no facet counts. */
/** The filter patch for a typed citing-year range: an end above the last
 * complete year (an open end always counts) rides with `partial`; a
 * range inside the complete years drops it again. */
export function citingRangePatch(
  range: string | undefined,
  completeMax: number,
): Partial<CitedSearchParams> {
  if (range === undefined) return { cy: undefined, partial: undefined };
  const end = rangeEnd(range);
  if (end === undefined || end > completeMax) return { cy: range, partial: true };
  return { cy: range, partial: undefined };
}

export function CitedFilters({
  params,
  facets,
  completeMax,
  onChange,
  loading,
  updating,
}: {
  params: CitedParams;
  facets: CitedFacets | null | undefined;
  /** The last complete citing year: the citing-year control offers it as
   * the end and marks typed ranges above it as incomplete. */
  completeMax: number;
  onChange: UpdateCitedParams;
  loading?: boolean;
  updating?: boolean;
}) {
  const t = useTranslations("cited");
  const tc = useTranslations("common");
  const oaLabels = useCitedOaLabels();
  const filters = params.filters;
  const level = filters.level ?? "faculty";

  const setFilter = (patch: Partial<CitedSearchParams>) =>
    onChange({ filters: { ...filters, ...patch } });
  const toggleMulti = (key: CitedMultiKey, value: string) =>
    setFilter({ [key]: toggleValue(filters[key], value) } as Partial<CitedSearchParams>);

  const hasUnits = (facets?.units.length ?? 0) > 0;
  const [readOpen, setReadOpen] = React.useState(true);
  const readPanelId = React.useId();

  const levelPicker = (
    <div className="mb-1 flex items-center gap-2 text-xs text-[var(--muted-foreground)]">
      <label htmlFor="cited-level">{t("filters.level")}</label>
      <select
        id="cited-level"
        value={level}
        onChange={(event) =>
          setFilter({ level: event.target.value as CitedSearchParams["level"], units: undefined })
        }
        className={selectClass}
      >
        {(["faculty", "group", "institute"] as const).map((value) => (
          <option key={value} value={value}>
            {t(`filters.level_${value}`)}
          </option>
        ))}
      </select>
    </div>
  );

  const facetOptions = (
    list: FacetCount[] | undefined,
    label?: (f: FacetCount) => string,
    swatch?: (f: FacetCount) => string | undefined,
  ): Option[] =>
    (list ?? []).map((f) => ({
      value: f.value,
      count: f.count,
      label: label ? label(f) : (f.label ?? f.value),
      swatch: swatch ? swatch(f) : undefined,
    }));

  const orNotRecorded = (f: FacetCount, fmt: (f: FacetCount) => string) =>
    f.value === "none" ? t("filters.notRecorded") : fmt(f);

  const citingGroups: GroupDef[] = [
    ...(hasUnits
      ? [
          {
            key: "units" as CitedMultiKey,
            label: t(`filters.level_${level}`),
            defaultOpen: true,
            searchable: level === "group",
            headerExtra: levelPicker,
            activeValues: filters.units ?? [],
            values: facetOptions(facets?.units, (f) =>
              // "none" marks citing authors outside any unit of this level.
              f.value === "none" ? t(`filters.unitsNone_${level}`) : (f.label ?? f.value),
            ),
          },
        ]
      : []),
    {
      key: "ctype",
      label: t("filters.ctype"),
      defaultOpen: false,
      activeValues: filters.ctype ?? [],
      values: facetOptions(facets?.ctype, (f) =>
        orNotRecorded(f, (item) => formatWorkType(tc, item.value)),
      ),
    },
  ];

  const oaGroup: GroupDef = {
    key: "oa",
    label: t("filters.oa"),
    defaultOpen: true,
    activeValues: filters.oa ?? [],
    values: facetOptions(
      facets?.oa,
      (f) => oaLabels[f.value as keyof typeof oaLabels] ?? f.label ?? f.value,
      (f) => citedOaColor(f.value as CitedOaGroup),
    ),
  };

  const citedGroupsAfterDeal: GroupDef[] = [
    {
      key: "stype",
      label: t("filters.stype"),
      defaultOpen: true,
      activeValues: filters.stype ?? [],
      values: facetOptions(facets?.stype, (f) =>
        orNotRecorded(f, (item) => sourceTypeLabel(item.value, t)),
      ),
    },
    {
      key: "pub",
      label: t("filters.pub"),
      defaultOpen: true,
      searchable: true,
      activeValues: filters.pub ?? [],
      values: facetOptions(facets?.pub, (f) => publisherRowLabel(f.value, f.label, t)),
    },
    {
      key: "imprint",
      label: t("filters.imprint"),
      defaultOpen: false,
      searchable: true,
      activeValues: filters.imprint ?? [],
      values: facetOptions(facets?.imprint),
    },
    {
      key: "src",
      label: t("filters.src"),
      defaultOpen: false,
      searchable: true,
      activeValues: filters.src ?? [],
      values: facetOptions(facets?.src, (f) =>
        orNotRecorded(f, (item) => item.label ?? item.value),
      ),
    },
    {
      key: "wtype",
      label: t("filters.wtype"),
      defaultOpen: false,
      activeValues: filters.wtype ?? [],
      values: facetOptions(facets?.wtype, (f) =>
        orNotRecorded(f, (item) => formatWorkType(tc, item.value)),
      ),
    },
    {
      key: "field",
      label: t("filters.field"),
      defaultOpen: false,
      searchable: true,
      activeValues: filters.field ?? [],
      values: facetOptions(facets?.field, (f) =>
        orNotRecorded(f, (item) => item.label ?? item.value),
      ),
    },
  ];

  const citedGroupsAfterRanges: GroupDef[] = [
    {
      key: "lic",
      label: t("filters.lic"),
      defaultOpen: false,
      activeValues: filters.lic ?? [],
      values: facetOptions(facets?.lic, (f) =>
        orNotRecorded(f, (item) => LICENCE_LABELS[item.value] ?? item.label ?? item.value),
      ),
    },
    {
      key: "lang",
      label: t("filters.lang"),
      defaultOpen: false,
      activeValues: filters.lang ?? [],
      values: facetOptions(facets?.lang, (f) =>
        orNotRecorded(f, (item) => languageLabel(item.value)),
      ),
    },
  ];

  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <p className="text-xs font-semibold text-[var(--muted-foreground)]">
          {t("filters.citingGroup")}
        </p>
        {citingGroups.map((group) => (
          <FacetSection
            key={group.key}
            group={group}
            onToggle={toggleMulti}
            loading={loading}
            updating={updating}
          />
        ))}
      </div>

      <div className="space-y-1 border-t border-[var(--border)] pt-3">
        <p className="text-xs font-semibold text-[var(--muted-foreground)]">
          {t("filters.citedGroup")}
        </p>
        <FacetSection
          key={oaGroup.key}
          group={oaGroup}
          onToggle={toggleMulti}
          loading={loading}
          updating={updating}
        />

        <details open className="group" role="group" aria-label={t("filters.deal")}>
          <summary className="flex cursor-pointer select-none list-none items-center justify-between gap-2 rounded py-1.5 text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)] [&::-webkit-details-marker]:hidden">
            <span>{t("filters.deal")}</span>
            <span className="flex items-center gap-1.5">
              {filters.deal && (
                <span className="rounded bg-[var(--brand-tint-bg)] px-1.5 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--primary-text)]">
                  1
                </span>
              )}
              <ChevronDown
                aria-hidden
                className="size-3.5 shrink-0 transition-transform group-open:rotate-180"
              />
            </span>
          </summary>
          <div className="mt-1.5 flex flex-col gap-1">
            {(
              [
                { value: "yes", label: t("filters.dealYes") },
                { value: "no", label: t("filters.dealNo") },
              ] as const
            ).map((opt) => {
              const active = filters.deal === opt.value;
              const cls = active
                ? "flex w-full items-center justify-between gap-2 rounded-lg border border-[var(--brand-tint-border)] bg-[var(--brand-tint-bg)] px-2.5 py-1.5 text-xs font-medium text-[var(--primary-text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2"
                : "flex w-full items-center justify-between gap-2 rounded-lg border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-xs text-[var(--muted-foreground)] hover:border-[var(--primary)] hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2";
              return (
                <button
                  key={opt.value}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setFilter({ deal: active ? undefined : opt.value })}
                  className={cls}
                >
                  <span>{opt.label}</span>
                  <span className="shrink-0 tabular-nums opacity-85">
                    {facets
                      ? (facets.deal.find((f) => f.value === opt.value)?.count ?? 0).toLocaleString(
                          "en",
                        )
                      : "—"}
                  </span>
                </button>
              );
            })}
          </div>
        </details>

        <div role="group" aria-label={t("filters.read")}>
          <div className="flex items-center gap-1">
            <button
              type="button"
              aria-expanded={readOpen}
              aria-controls={readPanelId}
              onClick={() => setReadOpen((prev) => !prev)}
              className="flex min-w-0 flex-1 cursor-pointer select-none items-center justify-between gap-2 rounded py-1.5 text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2"
            >
              <span>{t("filters.read")}</span>
              <span className="flex items-center gap-1.5">
                {filters.read && (
                  <span className="rounded bg-[var(--brand-tint-bg)] px-1.5 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--primary-text)]">
                    1
                  </span>
                )}
                <ChevronDown
                  aria-hidden
                  className={`size-3.5 shrink-0 transition-transform ${readOpen ? "rotate-180" : ""}`}
                />
              </span>
            </button>
            <InfoTip label={t("filters.read")} content={t("filters.readHint")} />
          </div>
          <div id={readPanelId} className={readOpen ? "mt-1.5 flex flex-col gap-1" : "hidden"}>
            {(
              [
                { value: "yes", label: t("filters.readYes") },
                { value: "no", label: t("filters.readNo") },
              ] as const
            ).map((opt) => {
              const active = filters.read === opt.value;
              const cls = active
                ? "flex w-full items-center justify-between gap-2 rounded-lg border border-[var(--brand-tint-border)] bg-[var(--brand-tint-bg)] px-2.5 py-1.5 text-xs font-medium text-[var(--primary-text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2"
                : "flex w-full items-center justify-between gap-2 rounded-lg border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-xs text-[var(--muted-foreground)] hover:border-[var(--primary)] hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2";
              return (
                <button
                  key={opt.value}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setFilter({ read: active ? undefined : opt.value })}
                  className={cls}
                >
                  <span>{opt.label}</span>
                  <span className="shrink-0 tabular-nums opacity-85">
                    {facets
                      ? (facets.read.find((f) => f.value === opt.value)?.count ?? 0).toLocaleString(
                          "en",
                        )
                      : "—"}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {citedGroupsAfterDeal.map((group) => (
          <FacetSection
            key={group.key}
            group={group}
            onToggle={toggleMulti}
            loading={loading}
            updating={updating}
          />
        ))}

        <details className="group" role="group" aria-label={t("filters.cy")}>
          <summary className="flex cursor-pointer select-none list-none items-center justify-between gap-2 rounded py-1.5 text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)] [&::-webkit-details-marker]:hidden">
            <span>{t("filters.cy")}</span>
            <ChevronDown
              aria-hidden
              className="size-3.5 shrink-0 transition-transform group-open:rotate-180"
            />
          </summary>
          <div className="mt-1.5">
            <RangeControl
              label={t("filters.cy")}
              value={filters.cy}
              year
              maxPlaceholder={String(completeMax)}
              onCommit={(next) => setFilter(citingRangePatch(next, completeMax))}
            />
          </div>
        </details>

        <details className="group" role="group" aria-label={t("filters.py")}>
          <summary className="flex cursor-pointer select-none list-none items-center justify-between gap-2 rounded py-1.5 text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)] [&::-webkit-details-marker]:hidden">
            <span>{t("filters.py")}</span>
            <ChevronDown
              aria-hidden
              className="size-3.5 shrink-0 transition-transform group-open:rotate-180"
            />
          </summary>
          <div className="mt-1.5">
            <RangeControl
              label={t("filters.py")}
              value={filters.py}
              year
              onCommit={(next) => setFilter({ py: next })}
            />
          </div>
        </details>

        <details className="group" role="group" aria-label={t("filters.age")}>
          <summary className="flex cursor-pointer select-none list-none items-center justify-between gap-2 rounded py-1.5 text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)] [&::-webkit-details-marker]:hidden">
            <span>{t("filters.age")}</span>
            <ChevronDown
              aria-hidden
              className="size-3.5 shrink-0 transition-transform group-open:rotate-180"
            />
          </summary>
          <div className="mt-1.5">
            <RangeControl
              label={t("filters.age")}
              value={filters.age}
              onCommit={(next) => setFilter({ age: next })}
            />
          </div>
        </details>

        {citedGroupsAfterRanges.map((group) => (
          <FacetSection
            key={group.key}
            group={group}
            onToggle={toggleMulti}
            loading={loading}
            updating={updating}
          />
        ))}

        <details open className="group" role="group" aria-label={t("filters.corpus")}>
          <summary className="flex cursor-pointer select-none list-none items-center justify-between gap-2 rounded py-1.5 text-xs font-medium text-[var(--muted-foreground)] hover:text-[var(--foreground)] [&::-webkit-details-marker]:hidden">
            <span>{t("filters.corpus")}</span>
            <ChevronDown
              aria-hidden
              className="size-3.5 shrink-0 transition-transform group-open:rotate-180"
            />
          </summary>
          <div className="mt-1.5 space-y-2">
            <label className="flex min-h-11 cursor-pointer items-center gap-2 text-xs min-[960px]:min-h-0">
              <input
                type="checkbox"
                checked={filters.clean !== false}
                onChange={(e) => setFilter({ clean: e.target.checked ? undefined : false })}
                className="size-3.5 accent-[var(--primary)]"
              />
              <span>{t("filters.clean")}</span>
            </label>
            <label className="flex min-h-11 items-center justify-between gap-2 text-xs text-[var(--muted-foreground)] min-[960px]:min-h-0">
              <span className="shrink-0">{t("filters.own")}</span>
              <select
                value={filters.own ?? "include"}
                onChange={(e) =>
                  setFilter({ own: e.target.value === "exclude" ? "exclude" : undefined })
                }
                className={selectClass}
              >
                <option value="include">{t("filters.ownInclude")}</option>
                <option value="exclude">{t("filters.ownExclude")}</option>
              </select>
            </label>
          </div>
        </details>
      </div>
    </div>
  );
}
