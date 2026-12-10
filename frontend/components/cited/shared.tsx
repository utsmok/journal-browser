"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import { formatInt } from "@/lib/format";
import type { LabelT } from "@/lib/work-type";
import type { components } from "@/lib/api-types";
import { errorMessage } from "@/lib/api";
import { displayPublisherName } from "@/lib/deal-links";
import { Button } from "@/components/ui/button";

/** Schemas lib/api.ts does not re-export. */
export type CitedOaSplit = components["schemas"]["CitedOaSplit"];

/** The seven open-access groups of the cited data, in stack order from
 * most to least accessible; `unknown` trails. Same order as the backend's
 * OA_GROUPS. */
export const CITED_OA_GROUPS = [
  "gold",
  "hybrid",
  "diamond",
  "bronze",
  "green",
  "closed",
  "unknown",
] as const;

export type CitedOaGroup = (typeof CITED_OA_GROUPS)[number];

const OA_COLORS: Record<CitedOaGroup, string> = {
  gold: "var(--oa-gold)",
  hybrid: "var(--oa-hybrid)",
  diamond: "var(--oa-diamond)",
  bronze: "var(--oa-bronze)",
  green: "var(--oa-green)",
  closed: "var(--oa-closed)",
  unknown: "var(--oa-unknown)",
};

/** Fill colour of one OA group, from the shared `--oa-*` spectrum. */
export function citedOaColor(group: CitedOaGroup): string {
  return OA_COLORS[group];
}

/** The age-mix buckets from the youngest to the oldest; negative ages
 * (the cited work is newer than the citing work) ride along as "under0". */
export const AGE_MIX_GROUPS = ["0-1", "2-5", "6-10", "11-15", "16-20", "21+"] as const;
export type AgeMixGroup = (typeof AGE_MIX_GROUPS)[number];

/** Fill colour of one age-mix bucket: the primary hue in six steps, light
 * for the youngest ages and full strength for "21 or more"; negative ages
 * get the unknown-status grey. */
export function citedAgeMixColor(bucket: string): string {
  if (bucket === "under0") return "var(--oa-unknown)";
  const step = AGE_MIX_GROUPS.indexOf(bucket as AgeMixGroup);
  const strength = [45, 58, 71, 84, 92, 100][step] ?? 100;
  return `color-mix(in oklab, var(--primary) ${strength}%, var(--card))`;
}

/** Display names of the seven OA groups (cited.json `shared.oa.*`). */
export function useCitedOaLabels(): Record<CitedOaGroup, string> {
  const t = useTranslations("cited");
  return React.useMemo(
    () => ({
      gold: t("shared.oa.gold"),
      hybrid: t("shared.oa.hybrid"),
      diamond: t("shared.oa.diamond"),
      bronze: t("shared.oa.bronze"),
      green: t("shared.oa.green"),
      closed: t("shared.oa.closed"),
      unknown: t("shared.oa.unknown"),
    }),
    [t],
  );
}

export type OaPart = { id: string; label: string; color: string; value: number };

/** The non-zero groups of an OA split, labelled and coloured, in stack
 * order; chart parts and bar segments both build on this. */
export function oaParts(split: CitedOaSplit, labels: Record<CitedOaGroup, string>): OaPart[] {
  return CITED_OA_GROUPS.map((group) => ({
    id: group,
    label: labels[group],
    color: citedOaColor(group),
    value: split[group] ?? 0,
  })).filter((part) => part.value > 0);
}

/** Inline stacked bar of one OA split; flexGrow splits the segments
 * exactly proportionally, zero groups drop out. With `needs` set, the
 * need-switch groups are replaced by the two read parts ("needs access
 * with / without read access"), as in the Overview's all-references
 * card. */
export function OaBar({
  split,
  labels,
  readLabels,
  need,
  needs,
  className = "h-2.5",
}: {
  split: CitedOaSplit;
  labels: Record<CitedOaGroup, string>;
  /** The need switch behind `needs`; defaults to closed-only. */
  need?: string[];
  /** Display names of the read split; required with `needs`. */
  readLabels?: Record<ReadSplitKey, string>;
  /** The covered and uncovered counts that replace the need groups. */
  needs?: { covered: number; uncovered: number };
  className?: string;
}) {
  const parts: OaPart[] = needs
    ? [
        ...oaParts(split, labels).filter(
          (part) =>
            !(needGroups(need) as readonly string[]).includes(part.id) && part.id !== "unknown",
        ),
        ...(needs.covered > 0
          ? [
              {
                id: "covered" as const,
                label: readLabels?.covered ?? "",
                color: READ_SPLIT_COLORS.covered,
                value: needs.covered,
              },
            ]
          : []),
        ...(needs.uncovered > 0
          ? [
              {
                id: "uncovered" as const,
                label: readLabels?.uncovered ?? "",
                color: READ_SPLIT_COLORS.uncovered,
                value: needs.uncovered,
              },
            ]
          : []),
      ]
    : oaParts(split, labels);
  if (parts.length === 0) return <span className="text-[var(--muted-foreground)]">—</span>;
  return (
    <div
      role="img"
      aria-label={parts.map((p) => `${p.label} ${formatInt(p.value)}`).join(", ")}
      className={`flex w-full min-w-16 overflow-hidden rounded-full bg-[var(--muted)] ${className}`}
    >
      {parts.map((part) => (
        <div
          key={part.id}
          style={{ backgroundColor: part.color, flexGrow: part.value, flexBasis: 0 }}
          title={`${part.label} ${formatInt(part.value)}`}
        />
      ))}
    </div>
  );
}

/** Fraction to a percentage, the same rounding as the partner table:
 * "12.3%", "<0.1%", "0%"; null and undefined read as an em dash. */
export function pct(share: number | null | undefined): string {
  if (share == null || Number.isNaN(share)) return "—";
  const value = share * 100;
  if (value > 0 && value < 0.1) return "<0.1%";
  return `${value.toFixed(1).replace(/\.0$/, "")}%`;
}

/** Horizontal dot legend of the seven OA groups. */
export function OaLegend({ compact = false }: { compact?: boolean }) {
  const labels = useCitedOaLabels();
  return (
    <div
      className={`flex flex-wrap items-center ${compact ? "gap-x-3 gap-y-1 text-[11px]" : "gap-x-4 gap-y-1.5 text-xs"} text-[var(--muted-foreground)]`}
    >
      {CITED_OA_GROUPS.map((group) => (
        <span key={group} className="inline-flex items-center gap-1.5">
          <span
            aria-hidden="true"
            className="inline-block h-2.5 w-2.5 shrink-0 rounded-full"
            style={{ backgroundColor: citedOaColor(group) }}
          />
          <span>{labels[group]}</span>
        </span>
      ))}
    </div>
  );
}

/** Float to "4.5" / "4" (median age, per-1,000 values). */
export function fmtOne(value: number | null | undefined): string {
  if (value == null) return "—";
  return value.toFixed(1).replace(/\.0$/, "");
}

/** Percentage-point delta of an API growth fraction: 0.017 reads as
 * "+1.7 pp", -0.009 as "-0.9 pp", 0 as "0.0 pp", null as "—". */
export function fmtGrowthPp(value: number | null | undefined): string {
  if (value == null || Number.isNaN(value)) return "—";
  const rounded = Math.round(value * 1000) / 10;
  if (Object.is(rounded, -0) || rounded === 0) return "0.0 pp";
  return `${rounded > 0 ? "+" : ""}${rounded.toFixed(1)} pp`;
}

/** The OA groups the current `need` switch counts as needing access, in
 * stack order; the switch defaults to `closed`. Values outside the three
 * need groups (gold, hybrid, diamond, unknown) never count. */
export function needGroups(need: string[] | undefined): CitedOaGroup[] {
  const want = need && need.length > 0 ? need : ["closed"];
  return CITED_OA_GROUPS.filter((group) => want.includes(group));
}

/** A labelled segmented switch (the counting-unit buttons, the open
 * access tab's mode switch): one pressed button per option. */
export function SwitchGroup<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: readonly { value: T; label: string }[];
  onChange: (next: T) => void;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1 text-xs min-[1024px]:min-h-0"
    >
      <span className="font-medium text-[var(--muted-foreground)]">{label}</span>
      <div className="flex max-w-full flex-wrap overflow-hidden rounded-[var(--radius)] border border-[var(--input)]">
        {options.map((option) => (
          <button
            key={option.value}
            type="button"
            aria-pressed={value === option.value}
            onClick={() => onChange(option.value)}
            className={`min-h-11 px-2.5 py-2 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[1024px]:min-h-0 min-[1024px]:py-1 min-[1024px]:text-xs ${
              value === option.value
                ? "bg-[var(--secondary)] font-medium text-[var(--secondary-foreground)]"
                : "bg-[var(--card)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
            }`}
          >
            {option.label}
          </button>
        ))}
      </div>
    </div>
  );
}

/** The three need groups in the fixed order of the switch, so message
 * keys build closed-first (`closed-bronze`), the order cited.json
 * defines. */
const NEED_KEY_ORDER = ["closed", "bronze", "green"] as const;

/** Message key tail under `shared.needDefs` for the current need switch:
 * the selected groups joined with "-" in fixed closed, bronze, green
 * order, so every switch combination resolves to an existing key. */
export function needsDefKey(need: string[] | undefined): string {
  const want = new Set(needGroups(need));
  return NEED_KEY_ORDER.filter((group) => want.has(group)).join("-");
}

/** Top-publisher id of the bundle row that groups works whose primary
 * source is a repository or another non-publisher host. Same value as
 * the backend's NO_PUBLISHER_ID. */
export const NO_PUBLISHER_ID = "no-publisher";

const CITED_PUBLISHER_ALIASES: Record<string, string> = {
  "Institute of Electrical and Electronics Engineers": "IEEE",
  "Multidisciplinary Digital Publishing Institute": "MDPI",
  Informa: "Informa (Taylor & Francis)",
  "Elsevier BV": "Elsevier",
  "Association for Computing Machinery": "ACM",
};

/** Label of one publisher row: "No publisher" for the repository
 * bundle, the display name when the row has one, the raw id when only
 * the id is known, and the unknown-publisher message when neither
 * exists (`none` is the API's sentinel for the null publisher). */
export function publisherRowLabel(
  id: string | null | undefined,
  name: string | null | undefined,
  t: LabelT,
): string {
  if (id === NO_PUBLISHER_ID) return t("shared.noPublisher");
  const display = displayPublisherName(name);
  if (display) return CITED_PUBLISHER_ALIASES[display] ?? display;
  if (id && id !== "none") return id;
  return t("shared.unknownPublisher");
}

/** Names of the four counting units for captions (cited.json
 * `shared.units.*`). */
export function useCitedUnitLabels(): Record<
  "references" | "cited" | "citing" | "authors",
  string
> {
  const t = useTranslations("cited");
  return React.useMemo(
    () => ({
      references: t("shared.units.references"),
      cited: t("shared.units.cited"),
      citing: t("shared.units.citing"),
      authors: t("shared.units.authors"),
    }),
    [t],
  );
}

/** Display name of a raw source type (OpenAlex source `type`), falling
 * back to the raw value (cited.json `shared.stype.*`). */
export function sourceTypeLabel(value: string | null | undefined, t: LabelT): string {
  if (!value) return "";
  const known: Record<string, string> = {
    journal: "shared.stype.journal",
    conference: "shared.stype.conference",
    "book series": "shared.stype.bookSeries",
    "book-series": "shared.stype.bookSeries",
    "ebook platform": "shared.stype.ebookPlatform",
    "ebook-platform": "shared.stype.ebookPlatform",
    repository: "shared.stype.repository",
    "postprint repository": "shared.stype.repository",
    "preprint repository": "shared.stype.repository",
    other: "shared.stype.other",
  };
  const key = known[value];
  return key ? t(key) : value;
}

/** Select styling shared by every cited tab control, matching the
 * journals toolbar: 44px tall for touch, 36px from 960px. */
export const selectClass =
  "h-11 min-w-0 max-w-full rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 text-sm text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[960px]:h-9";

/** Query error state: the app's error message plus a retry button. */
export function CitedError({ error, retry }: { error: unknown; retry: () => void }) {
  const tc = useTranslations("common");
  return (
    <div className="py-8">
      <p role="alert" className="text-[var(--destructive)]">
        {errorMessage(tc, error)}
      </p>
      <Button variant="outline" size="sm" className="mt-2" onClick={retry}>
        {tc("facets.retry")}
      </Button>
    </div>
  );
}

/** No rows for the current filters; offers the clear-filters action when
 * any filter is active. */
export function CitedEmpty({
  message,
  hasFilters,
  onClear,
}: {
  message: string;
  hasFilters: boolean;
  onClear: () => void;
}) {
  const t = useTranslations("cited");
  return (
    <div className="py-10 text-center">
      <p className="text-sm text-[var(--muted-foreground)]">{message}</p>
      {hasFilters && (
        <Button variant="outline" size="sm" className="mt-3" onClick={onClear}>
          {t("shared.clearFilters")}
        </Button>
      )}
    </div>
  );
}

/** The read split of the references that need access, in stack order:
 * covered by a read agreement, uncovered, and the references that need
 * no access at all (`open`, only in the age histogram). */
export const READ_SPLIT_KEYS = ["covered", "uncovered", "open"] as const;

export type ReadSplitKey = (typeof READ_SPLIT_KEYS)[number];

export const READ_SPLIT_COLORS: Record<ReadSplitKey, string> = {
  covered: "var(--primary)",
  uncovered: "var(--oa-closed)",
  open: "var(--oa-unknown)",
};

/** Display names of the three read-split parts (cited.json
 * `shared.read.*`). */
export function useCitedReadLabels(): Record<ReadSplitKey, string> {
  const t = useTranslations("cited");
  return React.useMemo(
    () => ({
      covered: t("shared.read.covered"),
      uncovered: t("shared.read.uncovered"),
      open: t("shared.read.open"),
    }),
    [t],
  );
}
