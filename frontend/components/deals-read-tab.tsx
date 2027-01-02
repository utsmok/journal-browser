"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { CollapsibleCard } from "@/components/collapsible-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Hint } from "@/components/ui/hint";
import { Input } from "@/components/ui/input";
import { StatusMessage } from "@/components/ui/status-message";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { useInstitution } from "@/hooks/use-institution";
import { useReadDeals } from "@/hooks/use-api";
import { errorMessage, type ReadDealOut, type ReadDealRuleOut } from "@/lib/api";
import { displayPublisherName } from "@/lib/deal-links";

const SELECT_CLASS =
  "h-9 w-full rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 text-sm min-[768px]:w-auto focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2";

type ReadSort = "refs_desc" | "title_asc";

const READ_LINK =
  "inline-flex items-center gap-1 text-[var(--primary-text)] underline-offset-4 hover:underline";

/** One rule as a short list line: the label (or raw value), the source
 * types it matches, and its year bounds. */
function ruleLine(rule: ReadDealRuleOut): string {
  const head = rule.label ?? rule.value ?? rule.rule_type;
  const parts = [head];
  if (rule.source_types?.length) parts.push(rule.source_types.join(", "));
  if (rule.from_year != null || rule.to_year != null) {
    parts.push(`${rule.from_year ?? "…"}–${rule.to_year ?? "…"}`);
  }
  return parts.join(" · ");
}

function ReadDealCard({
  deal,
  onOpenPublishingDeal,
}: {
  deal: ReadDealOut;
  onOpenPublishingDeal?: (dealId: number) => void;
}) {
  const t = useTranslations("deals");
  const inst = useInstitution();
  const period =
    deal.start_year != null || deal.end_year != null
      ? `${deal.start_year ?? "…"}–${deal.end_year ?? "…"}`
      : null;

  return (
    <CollapsibleCard
      id={`read-deal-${deal.id}`}
      title={deal.name}
      headerActions={
        <>
          <Badge variant="secondary">
            {deal.kind === "read_publish" ? t("read.kindReadPublish") : t("read.kindReadOnly")}
          </Badge>
          {deal.evidence_note ? (
            <Hint content={deal.evidence_note}>
              <Badge variant="muted" className="text-[10px] font-normal">
                {t(`read.evidence.${deal.evidence}`)}
              </Badge>
            </Hint>
          ) : (
            <Badge variant="muted" className="text-[10px] font-normal">
              {t(`read.evidence.${deal.evidence}`)}
            </Badge>
          )}
          {deal.deal_id != null && (
            <Hint content={t("read.dealLinkTitle")}>
              {onOpenPublishingDeal ? (
                <button
                  type="button"
                  onClick={() => onOpenPublishingDeal(deal.deal_id as number)}
                  className="text-xs font-normal text-[var(--primary-text)] underline-offset-2 hover:underline"
                >
                  {t("read.dealLink")}
                </button>
              ) : (
                <a
                  href={`#deal-${deal.deal_id}`}
                  className="text-xs font-normal text-[var(--primary-text)] underline-offset-2 hover:underline"
                >
                  {t("read.dealLink")}
                </a>
              )}
            </Hint>
          )}
        </>
      }
      description={
        <p className="line-clamp-2 text-sm text-[var(--muted-foreground)]">
          {deal.summary ?? deal.publisher_name ?? ""}
        </p>
      }
      contentClassName="space-y-3 text-sm"
    >
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs tabular-nums text-[var(--muted-foreground)]">
        {deal.publisher_name && <span>{displayPublisherName(deal.publisher_name)}</span>}
        {period && <span>{period}</span>}
        <span>{t("read.refsRead", { count: deal.references_read })}</span>
        <span>{t("read.closedRead", { count: deal.closed_read })}</span>
      </div>
      {deal.rules.length > 0 && (
        <div>
          <p className="mb-1 text-xs text-[var(--muted-foreground)]">{t("read.rulesLabel")}</p>
          <ul className="space-y-1">
            {deal.rules.map((rule, i) => (
              <li key={`${rule.rule_type}-${i}`} className="text-xs">
                {rule.note ? <Hint content={rule.note}>{ruleLine(rule)}</Hint> : ruleLine(rule)}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
        <Link href={`/${inst}/cited?tab=publishers`} className={READ_LINK}>
          {t("read.citedLink")}
        </Link>
        {deal.platform_url && (
          <a
            href={deal.platform_url}
            target="_blank"
            rel="noopener noreferrer"
            className={READ_LINK}
          >
            {t("read.platformLink")}
          </a>
        )}
      </div>
    </CollapsibleCard>
  );
}

/** The Read tab of the deals page: every read agreement of the
 * institution, with its own search box and sort. The publishing facets
 * (eligibility, caps, cost, curation) do not apply here. */
export function ReadDealsSection({
  onOpenPublishingDeal,
}: {
  onOpenPublishingDeal?: (dealId: number) => void;
} = {}) {
  const t = useTranslations("deals");
  const tc = useTranslations("common");
  const deals = useReadDeals();
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<ReadSort>("refs_desc");

  const rows = deals.data ?? [];
  const needle = query.trim().toLowerCase();
  const filtered = rows
    .filter((deal) =>
      needle
        ? [deal.name, deal.publisher_name, deal.summary, deal.evidence_note]
            .filter(Boolean)
            .join(" ")
            .toLowerCase()
            .includes(needle)
        : true,
    )
    .slice()
    .sort((a, b) => {
      if (sort === "title_asc") return a.name.localeCompare(b.name);
      const diff = b.references_read - a.references_read;
      return diff !== 0 ? diff : a.name.localeCompare(b.name);
    });

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <Input
          id="read-deals-search"
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Escape") e.currentTarget.blur();
          }}
          placeholder={t("filter.searchPlaceholder")}
          aria-label={t("filter.searchAria")}
          className="max-w-md flex-1"
        />
      </div>
      <Card className="relative overflow-hidden">
        <LoadingBar active={deals.isFetching && !deals.isPending} />
        <CardContent className="pt-5">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] pb-3">
            <StatusMessage variant="status" className="text-sm text-[var(--muted-foreground)]">
              {deals.data
                ? t("read.count", { count: filtered.length })
                : deals.isError
                  ? t("section.loadFailed")
                  : t("section.loading")}
            </StatusMessage>
            <div className="flex min-w-0 flex-col items-start gap-1 text-sm min-[768px]:flex-row min-[768px]:items-center min-[768px]:gap-2">
              <label
                htmlFor="read-deals-sort"
                className="whitespace-nowrap text-xs text-[var(--muted-foreground)]"
              >
                {t("sort.label")}
              </label>
              <select
                id="read-deals-sort"
                title={t("sort.title")}
                value={sort}
                onChange={(event) => setSort(event.target.value as ReadSort)}
                className={SELECT_CLASS}
              >
                <option value="refs_desc">{t("read.sortRefsDesc")}</option>
                <option value="title_asc">{t("sort.titleAsc")}</option>
              </select>
            </div>
          </div>

          {deals.isPending && <ListSkeletonRows rows={6} />}
          <StatusMessage variant="error" className="pt-10 text-center">
            {deals.isError ? errorMessage(tc, deals.error) : null}
          </StatusMessage>
          <StatusMessage
            variant="status"
            className="py-10 text-center text-sm text-[var(--muted-foreground)]"
          >
            {!deals.isError && deals.data && filtered.length === 0
              ? needle
                ? t("filter.empty")
                : t("read.empty")
              : null}
          </StatusMessage>
          {deals.isError ? (
            <div className="pb-10 text-center">
              <Button variant="outline" size="sm" className="mt-3" onClick={() => deals.refetch()}>
                {t("section.retry")}
              </Button>
            </div>
          ) : deals.data && filtered.length === 0 ? null : (
            <div className="grid gap-4 lg:grid-cols-2">
              {filtered.map((deal) => (
                <ReadDealCard
                  key={deal.id}
                  deal={deal}
                  onOpenPublishingDeal={onOpenPublishingDeal}
                />
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
