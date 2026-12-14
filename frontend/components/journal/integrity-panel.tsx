"use client";

import * as React from "react";
import { useTranslations } from "next-intl";

import { CollapsibleCard } from "@/components/collapsible-card";
import { Hint } from "@/components/ui/hint";
import { SourceNote } from "@/components/source-note";
import { External } from "@/components/journal/shared";
import type { Attribution, JournalIntegrity } from "@/lib/api";

type DoajPrinciples = {
  waiver_policy?: string | null;
  waiver_policy_url?: string | null;
  editorial_board_url?: string | null;
  plagiarism_policy?: string | null;
  deposit_policy?: string | null;
  deposit_policy_url?: string | null;
  aims_scope_url?: string | null;
  record_url?: string | null;
};

type CrossrefCoverage = Record<string, number> | null | undefined;

/** Coverage slugs surfaced as metadata-completeness signals. Unknown
 * slugs stay hidden. */
const COVERAGE_KEYS: Record<string, string> = {
  "orcids-current": "orcidsCurrent",
  "orcids-backfile": "orcidsBackfile",
  "affiliations-current": "affiliations",
  "references-backfile": "references",
  "abstracts-current": "abstracts",
};

/** Transparency and integrity signals for one journal: retractions,
 * DOAJ transparency declarations, watchlist matches, hyperprolific
 * authors, metadata completeness. Each signal carries its own source
 * link; nothing is combined into a score. */
export function IntegrityPanel({
  integrity,
  principles,
  coverage,
  retracted,
  retractedCrossref,
  attribution,
  short,
}: {
  integrity?: JournalIntegrity | null;
  principles?: DoajPrinciples | null;
  coverage?: CrossrefCoverage;
  retracted?: number | null;
  retractedCrossref?: number | null;
  attribution: Partial<Attribution>;
  short: string;
}) {
  const t = useTranslations("journals");
  const retr = integrity?.retractions ?? null;
  const prol = integrity?.hyperprolific ?? null;
  const hijacked = integrity?.hijacked ?? null;
  const withdrawal = integrity?.doaj_withdrawal ?? null;
  const principlesRows: { label: string; text?: string | null; url?: string | null }[] = principles
    ? [
        {
          label: t("integrity.waiverPolicy"),
          text: principles.waiver_policy,
          url: principles.waiver_policy_url,
        },
        {
          label: t("integrity.editorialBoard"),
          url: principles.editorial_board_url,
        },
        { label: t("integrity.plagiarism"), text: principles.plagiarism_policy },
        {
          label: t("integrity.depositPolicy"),
          text: principles.deposit_policy,
          url: principles.deposit_policy_url,
        },
        { label: t("integrity.aimsScope"), url: principles.aims_scope_url },
      ].filter((row) => row.text || row.url)
    : [];
  const coverageRows = Object.entries(COVERAGE_KEYS)
    .filter(([slug]) => coverage != null && slug in coverage)
    .map(([slug, key]) => ({ key, pct: (coverage ?? {})[slug] ?? 0 }));
  const empty =
    !retr &&
    !prol &&
    !hijacked &&
    !withdrawal &&
    principlesRows.length === 0 &&
    coverageRows.length === 0 &&
    !retracted;
  if (empty) return null;

  const fmtDate = (iso: string) =>
    new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });

  return (
    <CollapsibleCard
      id="integrity"
      compact
      title={t("integrity.title")}
      description={
        <p className="text-xs text-[var(--muted-foreground)]">{t("integrity.description")}</p>
      }
      contentClassName="space-y-4 text-sm"
    >
      {(retr || (retracted != null && retracted > 0)) && (
        <div className="space-y-2">
          <p className="font-semibold">{t("integrity.retractionsTitle")}</p>
          {retracted != null && retracted > 0 && (
            <p>
              {t("metrics.retractedLabel", { short })}:{" "}
              <span className="font-bold tabular-nums">{retracted.toLocaleString("en")}</span>
              {retractedCrossref != null && retractedCrossref > 0 && (
                <span className="ml-1 text-xs text-[var(--muted-foreground)]">
                  ({t("metrics.retractedCrossref", { count: retractedCrossref })})
                </span>
              )}
            </p>
          )}
          {retr && (
            <>
              <p>
                <Hint
                  content={t("integrity.rateHint", {
                    short,
                    from: String(retr.window_start),
                    to: String(retr.window_end),
                  })}
                >
                  {t("integrity.rateLabel")}
                </Hint>
                {": "}
                <span className="font-bold tabular-nums">
                  {retr.rate_per_10k != null ? retr.rate_per_10k.toFixed(1) : "—"}
                </span>{" "}
                <span className="text-xs text-[var(--muted-foreground)]">
                  {t("integrity.rateUnit", {
                    from: String(retr.window_start),
                    to: String(retr.window_end),
                  })}
                </span>
              </p>
              {retr.by_year.length > 0 && (
                <table className="w-full max-w-md text-xs">
                  <caption className="sr-only">{t("integrity.trendCaption")}</caption>
                  <thead>
                    <tr className="text-left text-[var(--muted-foreground)]">
                      <th scope="col" className="py-1 font-semibold">
                        {t("integrity.yearColumn")}
                      </th>
                      <th scope="col" className="py-1 text-right font-semibold">
                        {t("integrity.worksColumn")}
                      </th>
                      <th scope="col" className="py-1 text-right font-semibold">
                        {t("integrity.flaggedColumn")}
                      </th>
                    </tr>
                  </thead>
                  <tbody className="tabular-nums">
                    {retr.by_year
                      .slice()
                      .sort((a, b) => b.year - a.year)
                      .map((y) => (
                        <tr key={y.year} className="border-t border-[var(--border)]">
                          <td className="py-1">{y.year}</td>
                          <td className="py-1 text-right">{y.works.toLocaleString("en")}</td>
                          <td className="py-1 text-right">{y.flagged.toLocaleString("en")}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              )}
              <p className="text-xs text-[var(--muted-foreground)]">
                {t("integrity.flaggedSplit", {
                  count: retr.flagged_total,
                  confirmed: retr.confirmed_total,
                  only: retr.openalex_only_total,
                })}
              </p>
            </>
          )}
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <SourceNote {...(attribution ?? {})} codes={attribution?.caveat_codes} />
            <External href="https://openalex.org" className="min-h-0">
              OpenAlex
            </External>
            <External href="https://www.crossref.org" className="min-h-0">
              Crossref
            </External>
          </div>
        </div>
      )}

      {principlesRows.length > 0 && (
        <div className="space-y-2">
          <p className="font-semibold">{t("integrity.principlesTitle")}</p>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
            {principlesRows.map((row) => (
              <React.Fragment key={row.label}>
                <dt className="font-semibold">{row.label}</dt>
                <dd className="min-w-0 break-words">
                  {row.text}
                  {row.url && (
                    <>
                      {row.text ? " — " : ""}
                      <External href={row.url} className="min-h-0">
                        {row.label === t("integrity.editorialBoard")
                          ? t("integrity.boardLink")
                          : row.label}
                      </External>
                    </>
                  )}
                </dd>
              </React.Fragment>
            ))}
          </dl>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <External href="https://doaj.org" className="min-h-0">
              DOAJ
            </External>
            {principles?.record_url && (
              <External href={principles.record_url} className="min-h-0">
                {t("integrity.doajRecord")}
              </External>
            )}
          </div>
        </div>
      )}

      {withdrawal && (
        <div className="space-y-2">
          <p className="font-semibold">{t("integrity.withdrawalTitle")}</p>
          <p>
            {t("integrity.withdrawnOn", { date: fmtDate(withdrawal.withdrawn_on) })}
            {withdrawal.reason ? `: ${withdrawal.reason}` : ""}
          </p>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <External
              href="https://blog.doaj.org/2014/05/22/doaj-publishes-lists-of-journals-removed-and-added/"
              className="min-h-0"
            >
              {t("integrity.withdrawalSource")}
            </External>
          </div>
        </div>
      )}

      {hijacked && (
        <div className="space-y-2">
          <p className="font-semibold">{t("integrity.hijackedTitle")}</p>
          <p>{t("integrity.hijackedText")}</p>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <External
              href={
                hijacked.url ??
                "https://retractionwatch.com/the-retraction-watch-hijacked-journal-checker"
              }
              className="min-h-0"
            >
              {t("integrity.hijackedLink")}
            </External>
          </div>
        </div>
      )}

      {prol && prol.authors > 0 && (
        <div className="space-y-2">
          <p className="font-semibold">
            <Hint
              content={t("integrity.hyperHint", {
                threshold: prol.threshold_works,
                from: String(prol.window_start),
                to: String(prol.window_end),
              })}
            >
              {t("integrity.hyperTitle")}
            </Hint>
          </p>
          <p>
            {t("integrity.hyperText", {
              share: Math.round(prol.share * 100),
              count: prol.hyperprolific.toLocaleString("en"),
              total: prol.authors.toLocaleString("en"),
              threshold: prol.threshold_works,
            })}
          </p>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <External href="https://openalex.org" className="min-h-0">
              OpenAlex
            </External>
          </div>
        </div>
      )}

      {coverageRows.length > 0 && (
        <div className="space-y-2">
          <p className="font-semibold">
            <Hint content={t("integrity.coverageHint")}>{t("integrity.coverageTitle")}</Hint>
          </p>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
            {coverageRows.map((row) => (
              <React.Fragment key={row.key}>
                <dt className="font-semibold">{t(`integrity.coverage.${row.key}`)}</dt>
                <dd className="tabular-nums">{Math.round(row.pct * 100)}%</dd>
              </React.Fragment>
            ))}
          </dl>
          <div className="flex flex-wrap gap-x-4 gap-y-1">
            <External href="https://www.crossref.org" className="min-h-0">
              Crossref
            </External>
          </div>
        </div>
      )}

      {integrity?.built_at && (
        <p className="text-[11px] text-[var(--muted-foreground)]">
          {t("integrity.builtAt", { date: fmtDate(integrity.built_at) })}
        </p>
      )}
    </CollapsibleCard>
  );
}
