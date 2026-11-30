"use client";

import * as React from "react";
import { useTranslations } from "next-intl";

import { CollapsibleCard } from "@/components/collapsible-card";
import { SourceNote } from "@/components/source-note";
import type { Attribution } from "@/lib/api";

/** Coverage slugs we surface, most useful first. Unknown slugs stay hidden. */
export const CROSSREF_COVERAGE_KEYS: Record<string, string> = {
  "orcids-current": "orcidsCurrent",
  "orcids-backfile": "orcidsBackfile",
  "references-backfile": "references",
  "abstracts-current": "abstracts",
  "licenses-current": "licenses",
};

export type CrossrefRecord = {
  crossref_dois_by_year?: Record<string, number> | null;
  crossref_coverage?: Record<string, number> | null;
  crossref_harvested_at?: string | null;
};

/** Deposit volumes and metadata coverage from the Crossref journal
 * record. Rendered only when a record exists; DOAJ-only journals have
 * none (Crossref answers 404 for them). */
export function CrossrefCard({
  record,
  attribution,
}: {
  record: CrossrefRecord;
  attribution: Partial<Attribution>;
}) {
  const t = useTranslations("journals");
  const tc = useTranslations("common");
  const years = Object.entries(record.crossref_dois_by_year ?? {})
    .map(([year, dois]) => ({ year: Number(year), dois }))
    .sort((a, b) => b.year - a.year);
  const total = years.reduce((sum, y) => sum + y.dois, 0);
  const recent = years.slice(0, 10);
  const cov = record.crossref_coverage ?? {};
  const coverage = Object.entries(CROSSREF_COVERAGE_KEYS)
    .filter(([slug]) => slug in cov)
    .map(([slug, key]) => ({ key, pct: cov[slug] ?? 0 }));

  return (
    <CollapsibleCard
      id="crossref"
      compact
      title={t("crossref.title")}
      description={
        <p className="text-xs text-[var(--muted-foreground)]">{t("crossref.description")}</p>
      }
      contentClassName="space-y-3 text-sm"
    >
      {total > 0 && (
        <p>
          {t("crossref.total", { count: total })}{" "}
          {t("crossref.recentWindow", {
            from: String(recent.at(-1)?.year ?? ""),
            to: String(recent[0]?.year ?? ""),
          })}
        </p>
      )}
      {recent.length > 0 && (
        <table className="w-full max-w-md text-xs">
          <thead>
            <tr className="text-left text-[var(--muted-foreground)]">
              <th scope="col" className="py-1 font-semibold">
                {t("crossref.yearColumn")}
              </th>
              <th scope="col" className="py-1 font-semibold">
                {t("crossref.doisColumn")}
              </th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {recent.map((y) => (
              <tr key={y.year} className="border-t border-[var(--border)]">
                <td className="py-1">{y.year}</td>
                <td className="py-1">{y.dois.toLocaleString("en")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {coverage.length > 0 && (
        <div>
          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-[var(--muted-foreground)]">
            {t("crossref.coverageHeading")}
          </h3>
          <ul className="list-disc space-y-0.5 pl-4 text-xs">
            {coverage.map((c) => (
              <li key={c.key}>
                {t(`crossref.coverage.${c.key}`, { pct: Math.round(c.pct * 100) })}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="border-t border-[var(--border)] pt-3">
        <SourceNote
          {...attribution}
          codes={attribution.caveat_codes}
          howBuilt={tc("sourceNote.explain.crossrefJournals")}
        />
      </div>
    </CollapsibleCard>
  );
}
