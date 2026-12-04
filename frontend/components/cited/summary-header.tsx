"use client";

import { useTranslations } from "next-intl";

import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { useCitedUnitLabels } from "@/components/cited/shared";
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

  const cyRange =
    params.filters.cy ??
    (summary?.year_range ? `${summary.year_range.min}–${summary.year_range.max}` : "—");

  return (
    <div className="mt-3">
      {totals && (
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
