"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import type { CitedParams } from "@/components/cited/cited-params";
import {
  CITED_OA_GROUPS,
  citedOaColor,
  OaBar,
  OaLegend,
  oaParts,
  pct,
  useCitedOaLabels,
} from "@/components/cited/shared";
import { Histogram } from "@/components/charts/histogram";
import { LoadingBar } from "@/components/loading-bar";
import { Badge } from "@/components/ui/badge";
import { Hint } from "@/components/ui/hint";
import { formatInt } from "@/lib/format";
import { useCitedPublisher } from "@/hooks/use-api";

const journalLink = "text-[var(--primary-text)] underline-offset-4 hover:underline";

/** The publisher detail, shown inline under an expanded imprint (or
 * publisher) row: the imprint's journals, the age histogram, and the
 * current deals that cover the publisher's cited journals. */
export function PublisherDrawer({
  inst,
  params,
  publisherId,
  publisherName,
  imprintId,
  imprintName,
}: {
  inst: string;
  params: CitedParams;
  publisherId: string | undefined;
  publisherName: string;
  imprintId?: string | null;
  imprintName?: string | null;
}) {
  const t = useTranslations("cited");
  const oaLabels = useCitedOaLabels();
  const detail = useCitedPublisher(publisherId, params.filters, params.unit);

  const imprints = detail.data?.imprints ?? [];
  const activeImprint = imprintId ? imprints.find((i) => i.id === imprintId) : undefined;
  const scopeRefs = activeImprint ? activeImprint.references : (detail.data?.references ?? 0);
  const scopeShare = detail.data
    ? activeImprint
      ? detail.data.references > 0
        ? detail.data.share * (activeImprint.references / detail.data.references)
        : 0
      : detail.data.share
    : 0;
  const journals = activeImprint?.journals ?? detail.data?.journals ?? [];
  const bars = (detail.data?.age_histogram ?? []).map((bucket) => ({
    label: bucket.label,
    parts: oaParts(bucket.oa, oaLabels),
  }));
  const trend = detail.data?.trend;
  const trendBars = trend
    ? trend.years.map((year, k) => ({
        label: String(year),
        parts: CITED_OA_GROUPS.map((group) => ({
          id: group,
          label: oaLabels[group],
          color: citedOaColor(group),
          value: trend.parts[group]?.[k] ?? 0,
        })),
      }))
    : [];
  const faculties = detail.data?.faculties ?? [];
  const maxFaculty = Math.max(1, ...faculties.map((f) => f.count));
  const deals = detail.data?.deals ?? [];

  return (
    <div className="mt-2 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--muted)]/40 p-3">
      {detail.data && (
        <div className="space-y-1">
          <p className="text-xs text-[var(--muted-foreground)]">
            {imprintId ? (imprintName ?? activeImprint?.name ?? publisherName) : publisherName}
            {" · "}
            {formatInt(scopeRefs)}
            {" · "}
            {t("drawer.share", { share: pct(scopeShare) })}
          </p>
          <p className="text-xs text-[var(--muted-foreground)]">
            {imprintId
              ? t("drawer.scopeImprint", {
                  imprint: imprintName ?? activeImprint?.name ?? imprintId,
                  publisher: publisherName,
                })
              : t("drawer.scopePublisher")}
          </p>
          <p className="text-xs text-[var(--muted-foreground)]">
            {t("drawer.readLine", {
              read: formatInt(detail.data.in_read),
              deal: formatInt(detail.data.in_deal),
            })}
          </p>
          <OaLegend compact />
        </div>
      )}
      <LoadingBar active={detail.isFetching && !detail.isPending} />

      {detail.isError ? (
        <p role="alert" className="mt-2 text-sm text-[var(--destructive)]">
          {t("drawer.error")}
        </p>
      ) : (
        <div className="mt-3 space-y-5">
          <section aria-label={t("drawer.journals", { name: imprintName ?? publisherName })}>
            <h5 className="text-sm font-semibold">
              {t("drawer.journals", { name: imprintName ?? publisherName })}
            </h5>
            {journals.length === 0 ? (
              <p className="mt-1 text-sm text-[var(--muted-foreground)]">
                {t("drawer.journalsEmpty")}
              </p>
            ) : (
              <ul className="mt-1.5 space-y-1.5">
                {journals.slice(0, 10).map((journal) => (
                  <li
                    key={journal.source_id}
                    className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-sm"
                  >
                    <span className="min-w-0">
                      {journal.issn_l ? (
                        <a
                          href={`/${inst}/journals/${encodeURIComponent(journal.issn_l)}`}
                          className={journalLink}
                        >
                          {journal.name ?? journal.source_id}
                        </a>
                      ) : (
                        <span className="text-[var(--foreground)]">
                          {journal.name ?? journal.source_id}
                        </span>
                      )}
                    </span>
                    <span className="flex items-center gap-2 text-xs tabular-nums text-[var(--muted-foreground)]">
                      {journal.deal?.name && <span>{journal.deal.name}</span>}
                      {journal.in_read > 0 && (
                        <span className="inline-flex items-center gap-1">
                          <Hint content={journal.read_deal_name ?? t("drawer.readBadgeTitle")}>
                            <Badge variant="muted" className="text-[10px] font-normal">
                              {t("drawer.readBadge")}
                            </Badge>
                          </Hint>
                          {journal.read_deal_name && <span>{journal.read_deal_name}</span>}
                        </span>
                      )}
                      <span>{formatInt(journal.needs_access)}</span>
                      <OaBar split={journal.oa} labels={oaLabels} className="h-2 w-20" />
                      <span className="w-12 text-right">{formatInt(journal.references)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {trendBars.length > 0 && (
            <section aria-label={t("drawer.trend")}>
              <h5 className="text-sm font-semibold">{t("drawer.trend")}</h5>
              <div className="mt-2">
                <Histogram
                  bars={trendBars}
                  xName={t("tabs.trend.citingYear")}
                  formatValue={formatInt}
                  ariaLabel={t("drawer.trend")}
                />
              </div>
            </section>
          )}

          {faculties.length > 0 && (
            <section aria-label={t("drawer.faculties")}>
              <h5 className="text-sm font-semibold">{t("drawer.faculties")}</h5>
              <ul className="mt-1.5 space-y-1.5">
                {faculties.map((fac) => (
                  <li key={fac.value} className="space-y-0.5 text-xs">
                    <div className="flex items-baseline justify-between gap-2">
                      <span className="truncate font-medium text-[var(--foreground)]">
                        {fac.label ?? fac.value}
                      </span>
                      <span className="shrink-0 tabular-nums text-[var(--muted-foreground)]">
                        {formatInt(fac.count)}
                      </span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--muted)]">
                      <div
                        className="h-full rounded-full bg-[var(--primary)]"
                        style={{ width: `${Math.round((fac.count / maxFaculty) * 100)}%` }}
                      />
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {bars.length > 0 && (
            <section aria-label={t("drawer.age")}>
              <h5 className="text-sm font-semibold">{t("drawer.age")}</h5>
              <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                {t("drawer.ageCaption")}
              </p>
              <div className="mt-2">
                <Histogram
                  bars={bars}
                  xName={t("filters.age")}
                  formatValue={formatInt}
                  ariaLabel={t("drawer.age")}
                />
              </div>
            </section>
          )}

          <section aria-label={t("drawer.deals")}>
            <h5 className="text-sm font-semibold">{t("drawer.deals")}</h5>
            {deals.length === 0 ? (
              <p className="mt-1 text-sm text-[var(--muted-foreground)]">
                {t("drawer.dealsEmpty")}
              </p>
            ) : (
              <ul className="mt-1.5 space-y-1.5 text-sm">
                {deals.map((deal) => (
                  <li
                    key={deal.id}
                    className="flex flex-wrap items-baseline justify-between gap-x-3"
                  >
                    <span>
                      {deal.name ?? deal.consortium ?? `#${deal.id}`}
                      <span className="ml-1.5 text-xs text-[var(--muted-foreground)]">
                        {deal.status}
                      </span>
                    </span>
                    <span className="text-xs tabular-nums text-[var(--muted-foreground)]">
                      {deal.start_year != null || deal.end_year != null
                        ? `${deal.start_year ?? "…"}–${deal.end_year ?? "…"} · `
                        : ""}
                      {t("drawer.dealJournals", { count: deal.journals })}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
