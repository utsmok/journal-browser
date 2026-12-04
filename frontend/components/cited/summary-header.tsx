"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { needsDefKey, pct, useCitedUnitLabels } from "@/components/cited/shared";
import { formatInt } from "@/lib/format";
import type { CitedSummaryResponse, CitedUnit } from "@/lib/api";
import { useSiteMeta } from "@/hooks/use-site-meta";

const UNITS: readonly CitedUnit[] = ["references", "cited"];

const groupClass =
  "rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-3 py-2";
const emphasisGroupClass =
  "rounded-[var(--radius)] border border-[var(--primary)]/50 bg-[var(--primary)]/5 px-3 py-2";
const unitLabel = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);

/** The proxy note, the harvest coverage line, the six headline numbers,
 * and the counting-unit switch. */
export function SummaryHeader({
  params,
  update,
  summary,
  updating,
}: {
  params: CitedParams;
  update: UpdateCitedParams;
  summary: CitedSummaryResponse | undefined;
  updating?: boolean;
}) {
  const t = useTranslations("cited");
  const site = useSiteMeta();
  const unitLabels = useCitedUnitLabels();
  const coverage = summary?.coverage;
  const totals = summary?.totals;
  const provisional = coverage?.backfill_complete === false;
  const needDef = t(`shared.needDefs.${needsDefKey(params.filters.need)}`);

  const cyRange =
    params.filters.cy ??
    (summary?.year_range ? `${summary.year_range.min}–${summary.year_range.max}` : "—");

  const stats: {
    label: string;
    value: string;
    sub?: string;
    title?: string;
    emphasis?: boolean;
  }[] = totals
    ? [
        {
          label: unitLabel(unitLabels[totals.unit]),
          value: formatInt(totals.count),
        },
        { label: t("summary.publishers"), value: formatInt(totals.publishers) },
        {
          label: t("summary.needsAccess"),
          value: `${formatInt(totals.needs_access)} (${pct(totals.needs_access_share)})`,
          title: needDef,
        },
        {
          label: t("summary.readCovered"),
          value: formatInt(totals.in_read),
          sub: t("summary.readCoveredSub", { share: pct(totals.in_read_share) }),
          title: t("summary.readCoveredTitle"),
        },
        {
          label: t("summary.uncovered"),
          value: formatInt(totals.needs_access_uncovered),
          sub: t("summary.uncoveredSub", {
            share: pct(totals.needs_access_uncovered_share),
            unit: unitLabels[totals.unit],
          }),
          title: t("summary.uncoveredTitle"),
          emphasis: true,
        },
        {
          label: t("summary.publishingDeal"),
          value: formatInt(totals.in_deal),
          sub: t("summary.publishingDealSub", { share: pct(totals.in_deal_share) }),
          title: t("summary.publishingDealTitle"),
        },
      ]
    : [];

  return (
    <div className="mt-3">
      {coverage && totals && (
        <p className="max-w-prose text-sm text-[var(--foreground)]">
          {t("explainer", {
            citingWorks: formatInt(coverage.citing_works_with_refs),
            inst: site.short || site.name,
            years: cyRange,
            references: formatInt(totals.count),
            citedWorks: formatInt(totals.cited_works),
            publishers: formatInt(totals.publishers),
          })}
        </p>
      )}
      <p className="mt-1 max-w-prose text-sm text-[var(--muted-foreground)]">{t("proxyNote")}</p>
      {coverage && (
        <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
          {t("coverage.line", {
            matched: formatInt(coverage.matched_works),
            pure: formatInt(coverage.pure_works),
            inst: site.short || site.name,
            withRefs: formatInt(coverage.citing_works_with_refs),
            // The harvest window, not the page's year filter.
            from: String(coverage.from_year ?? summary?.year_range.min ?? "—"),
          })}
          {!coverage.backfill_complete &&
            " " +
              t("coverage.backfill", {
                fetched: formatInt(coverage.cited_fetched),
                total: formatInt(coverage.cited_total),
              })}
        </p>
      )}
      {provisional && (
        <p
          role="note"
          className="mt-2 max-w-prose rounded-[var(--radius)] border border-[var(--border)] bg-[var(--muted)]/50 px-3 py-2 text-xs text-[var(--foreground)]"
        >
          {t("coverage.provisional")}
        </p>
      )}

      {stats.length > 0 && (
        <dl
          aria-label={t("summary.ariaLabel")}
          className={`mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6 ${
            updating
              ? "opacity-75 transition-opacity duration-150"
              : "transition-opacity duration-150"
          }`}
        >
          {stats.map((stat) => (
            <div
              key={stat.label}
              className={stat.emphasis ? emphasisGroupClass : groupClass}
              title={stat.title}
            >
              <dt className="text-xs text-[var(--muted-foreground)]">{stat.label}</dt>
              <dd className="mt-0.5 text-xl font-semibold tabular-nums">{stat.value}</dd>
              {stat.sub && (
                <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">{stat.sub}</p>
              )}
            </div>
          ))}
        </dl>
      )}
      <p className="mt-2 max-w-prose text-xs text-[var(--muted-foreground)]">
        {t("dealRegisterCaveat")}
      </p>

      <div
        role="group"
        aria-label={t("shared.unitLabel")}
        className="mt-4 flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1 text-xs min-[1024px]:min-h-0"
      >
        <span className="font-medium text-[var(--muted-foreground)]">{t("shared.unitLabel")}</span>
        <div className="flex max-w-full flex-wrap overflow-hidden rounded-[var(--radius)] border border-[var(--input)]">
          {UNITS.map((unit) => (
            <button
              key={unit}
              type="button"
              aria-pressed={params.unit === unit}
              onClick={() => update({ unit })}
              className={`min-h-11 px-2.5 py-2 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[1024px]:min-h-0 min-[1024px]:py-1 min-[1024px]:text-xs ${
                params.unit === unit
                  ? "bg-[var(--secondary)] font-medium text-[var(--secondary-foreground)]"
                  : "bg-[var(--card)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              }`}
            >
              {unitLabel(unitLabels[unit])}
            </button>
          ))}
        </div>
        <span className="text-[var(--muted-foreground)]">{t("unitHint")}</span>
      </div>
    </div>
  );
}
