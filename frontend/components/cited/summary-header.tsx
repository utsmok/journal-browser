"use client";

import { useTranslations } from "next-intl";

import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { SwitchGroup, useCitedUnitLabels } from "@/components/cited/shared";
import { formatInt } from "@/lib/format";
import type { CitedSummaryResponse, CitedUnit } from "@/lib/api";
import { useSiteMeta } from "@/hooks/use-site-meta";

const UNITS: readonly CitedUnit[] = ["references", "cited"];

const unitLabel = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);

/** The explainer line, the proxy note, the harvest coverage line, and the
 * counting-unit switch. The headline numbers live in the Overview view,
 * on the needs-access base. */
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

  const displayMaxYear =
    summary?.year_range?.max != null
      ? params.filters.partial
        ? summary.year_range.max
        : Math.min(
            summary.year_range.max,
            summary.year_range.complete_max ?? summary.year_range.max,
          )
      : undefined;
  const cyRange =
    params.filters.cy ??
    (summary?.year_range?.min != null && displayMaxYear !== undefined
      ? `${summary.year_range.min} to ${displayMaxYear}`
      : "—");

  return (
    <div className="mt-3">
      {totals ? (
        <p
          className={`max-w-prose text-sm text-[var(--foreground)] transition-opacity duration-150 ${
            updating ? "opacity-75" : ""
          }`}
        >
          {t("explainer", {
            // The distinct citing works inside the current filters, not
            // the university-wide harvest count.
            citingWorks: formatInt(totals.citing_works),
            inst: site.short || site.name,
            years: cyRange,
            references: formatInt(totals.count),
            citedWorks: formatInt(totals.cited_works),
            publishers: formatInt(totals.publishers),
          })}
        </p>
      ) : (
        <div aria-hidden className="h-5 max-w-xl animate-pulse rounded bg-[var(--muted)]" />
      )}
      <p className="mt-1 max-w-prose text-sm text-[var(--muted-foreground)]">{t("proxyNote")}</p>
      {coverage ? (
        <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
          {t("coverage.line", {
            matched: formatInt(coverage.matched_works),
            pure: formatInt(coverage.pure_works),
            inst: site.short || site.name,
            withRefs: formatInt(coverage.citing_works_with_refs),
            openalex: formatInt(coverage.lists_from_openalex),
            jats: formatInt(coverage.lists_from_jats),
            both: formatInt(coverage.lists_from_both),
            // The harvest window, not the page's year filter.
            from: String(coverage.from_year ?? summary?.year_range.min ?? "—"),
          })}
          {!coverage.backfill_complete &&
            " " +
              t("coverage.backfill", {
                fetched: formatInt(coverage.cited_fetched),
                total: formatInt(coverage.cited_total),
              })}
          {" " +
            t("coverage.states", {
              empty: formatInt(coverage.refs_empty),
              unreadable: formatInt(coverage.refs_unreadable),
              notAsked: formatInt(coverage.refs_not_asked),
            })}
        </p>
      ) : (
        <div aria-hidden className="mt-1 h-4 max-w-lg animate-pulse rounded bg-[var(--muted)]" />
      )}
      {provisional && (
        <p
          role="note"
          className="mt-2 max-w-prose rounded-[var(--radius)] border border-[var(--border)] bg-[var(--muted)]/50 px-3 py-2 text-xs text-[var(--foreground)]"
        >
          {t("coverage.provisional")}
        </p>
      )}

      <div className="mt-4 text-xs">
        <SwitchGroup<CitedUnit>
          label={t("shared.unitLabel")}
          value={params.unit}
          options={UNITS.map((unit) => ({
            value: unit,
            label: unitLabel(unitLabels[unit]),
          }))}
          onChange={(unit) => update({ unit })}
        />
        <span className="ml-3 text-[var(--muted-foreground)]">{t("unitHint")}</span>
      </div>
    </div>
  );
}
