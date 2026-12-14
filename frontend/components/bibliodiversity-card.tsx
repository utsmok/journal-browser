"use client";

import { useTranslations } from "next-intl";

import { InfoTip } from "@/components/ui/hint";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { useBibliodiversity } from "@/hooks/use-api";
import { errorMessage } from "@/lib/api";
import { countryName } from "@/lib/format";
import type { BibliodiversityShare } from "@/lib/api";

/** Publisher-type slugs (Jisc relationship or ROR types, mapped
 * server-side) to message keys; unknown slugs fall back to the raw value. */
const TYPE_KEYS: Record<string, string> = {
  unknown: "typeUnknown",
  commercial: "typeCommercial",
  society_nonprofit: "typeSocietyNonprofit",
  university_press: "typeUniversityPress",
  independent: "typeIndependent",
  government: "typeGovernment",
};

/** Shares round to whole percents, smaller ones keep one decimal, and a
 * nonzero share below that shows as "<0.1%" rather than "0.0%". */
function pct(share: number): string {
  const v = share * 100;
  if (v > 0 && v < 0.05) return "<0.1%";
  return v >= 9.5 ? `${Math.round(v)}%` : `${v.toFixed(1)}%`;
}

function ShareRows({
  rows,
  heading,
  hint,
  labelOf,
}: {
  rows: BibliodiversityShare[];
  heading: string;
  hint: string;
  labelOf?: (value: string) => string;
}) {
  if (rows.length === 0) return null;
  return (
    <div className="text-xs">
      <p className="mb-1 inline-flex items-center gap-1 font-medium text-[var(--foreground)]">
        {heading}
        <InfoTip label={heading} content={hint} />
      </p>
      <ul className="flex flex-wrap gap-x-3 gap-y-0.5 text-[var(--muted-foreground)]">
        {rows.map((row) => (
          <li key={row.value} className="whitespace-nowrap tabular-nums">
            {labelOf ? labelOf(row.value) : row.value}{" "}
            <span className="text-[var(--foreground)]">{pct(row.share)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ShareRow({ label, hint, value }: { label: string; hint: string; value: string | null }) {
  if (value === null) return null;
  return (
    <div className="flex items-baseline justify-between gap-2">
      <dt className="inline-flex items-center gap-1 text-[var(--muted-foreground)]">
        {label}
        <InfoTip label={label} content={hint} />
      </dt>
      <dd className="tabular-nums">{value}</dd>
    </div>
  );
}

/**
 * The institution's publishing-portfolio indicators (diamond OA, non-
 * English venues, small publishers, publisher types and countries,
 * subject diversity), framed by Ithaka S+R "Assessing collections for
 * bibliodiversity" (November 2026). Shown on the unfiltered publisher
 * directory, which seeds it; renders nothing while the endpoint has no
 * answer.
 */
export function BibliodiversityCard() {
  const t = useTranslations("publishers");
  const tc = useTranslations("common");
  const { data, isPending, isError, error, refetch } = useBibliodiversity();

  if (isPending) {
    return (
      <Card className="mb-6">
        <CardContent className="space-y-3 pt-5" aria-busy="true">
          <div className="h-4 w-48 animate-pulse rounded bg-[var(--muted)]" />
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="h-12 animate-pulse rounded bg-[var(--muted)]" />
            <div className="h-12 animate-pulse rounded bg-[var(--muted)]" />
            <div className="h-12 animate-pulse rounded bg-[var(--muted)]" />
            <div className="h-12 animate-pulse rounded bg-[var(--muted)]" />
          </div>
        </CardContent>
      </Card>
    );
  }
  if (isError) {
    return (
      <Card className="mb-6">
        <CardContent className="flex flex-wrap items-center justify-between gap-3 pt-5 text-sm">
          <p role="alert" className="text-[var(--destructive)]">
            {errorMessage(tc, error)}
          </p>
          <Button type="button" variant="outline" size="sm" onClick={() => refetch()}>
            {t("results.retry")}
          </Button>
        </CardContent>
      </Card>
    );
  }
  if (!data || data.venue_works === 0) return null;

  const div = data.subject_diversity;
  return (
    <Card className="mb-6">
      <CardContent className="pt-5">
        <div className="mb-4 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h2 className="text-base font-semibold">{t("biblio.title")}</h2>
          <p className="text-xs tabular-nums text-[var(--muted-foreground)]">
            {t("biblio.window", {
              from: data.window_start,
              to: data.window_end,
              resolved: data.venue_works.toLocaleString("en"),
              total: data.works.toLocaleString("en"),
            })}
          </p>
        </div>
        <dl className="grid gap-x-8 gap-y-2.5 sm:grid-cols-2">
          <ShareRow
            label={t("biblio.diamond.label")}
            hint={t("biblio.diamond.hint", { threshold: data.small_publisher_journals })}
            value={pct(data.diamond_share)}
          />
          <ShareRow
            label={t("biblio.nonEnglish.label")}
            hint={t("biblio.nonEnglish.hint", {
              unknown: pct(data.unknown_language_share),
            })}
            value={pct(data.non_english_share)}
          />
          <ShareRow
            label={t("biblio.smallPublisher.label", { threshold: data.small_publisher_journals })}
            hint={t("biblio.smallPublisher.hint", { threshold: data.small_publisher_journals })}
            value={pct(data.small_publisher_share)}
          />
          <ShareRow
            label={t("biblio.diversity.label")}
            hint={t("biblio.diversity.hint")}
            value={
              div && div.shannon != null
                ? t("biblio.diversity.value", {
                    shannon: div.shannon.toFixed(2),
                    simpson: div.simpson != null ? div.simpson.toFixed(2) : "—",
                    count: div.subfields,
                  })
                : null
            }
          />
        </dl>
        <div className="mt-4 grid gap-x-8 gap-y-3 sm:grid-cols-2">
          <ShareRows
            rows={data.publisher_types}
            heading={t("biblio.publisherTypes")}
            hint={t("biblio.publisherTypesHint")}
            labelOf={(value) => (TYPE_KEYS[value] ? t(`biblio.${TYPE_KEYS[value]}`) : value)}
          />
          <ShareRows
            rows={data.publisher_countries}
            heading={t("biblio.publisherCountries")}
            hint={t("biblio.publisherCountriesHint")}
            labelOf={(value) =>
              value === "unknown"
                ? t("biblio.countryUnknown")
                : value === "other"
                  ? t("biblio.countryOther")
                  : countryName(value)
            }
          />
        </div>
        <p className="mt-4 text-xs text-[var(--muted-foreground)]">
          {t("biblio.framing")}{" "}
          <a
            href="https://sr.ithaka.org/publications/assessing-collections-for-bibliodiversity/"
            target="_blank"
            rel="noopener noreferrer"
            className="underline underline-offset-2 hover:text-[var(--foreground)]"
          >
            {t("biblio.framingSource")}
          </a>
        </p>
      </CardContent>
    </Card>
  );
}
