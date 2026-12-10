"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

import { Sparkline } from "@/components/charts/sparkline";
import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import { PublisherDrawer } from "@/components/cited/publisher-drawer";
import { CitedEmpty, CitedError, fmtGrowthPp, fmtOne, pct } from "@/components/cited/shared";
import { SortHead } from "@/components/ui/sort-head";
import { GapCsvButton } from "@/components/gap-csv-button";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useCitedAgreements } from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import type { CitedAgreementRow } from "@/lib/api";
import { citedCsvHref } from "@/lib/api";
import { formatInt } from "@/lib/format";

/** Change between the first and the last non-null value on or below `cutoff`,
 * as a fraction for fmtGrowthPp; null with fewer than two complete values. */
function growth(
  trend: { years: number[]; values: (number | null)[] },
  cutoff: number,
): number | null {
  const present = trend.values.filter((v, i) => v != null && (trend.years[i] ?? cutoff) <= cutoff);
  if (present.length < 2) return null;
  return (present.at(-1) as number) - (present[0] as number);
}

/** One agreement row; expanded, it opens the publisher drawer for the
 * agreement's publisher. */
function AgreementRow({
  inst,
  params,
  row,
  completeMax,
  open,
  onToggle,
}: {
  inst: string;
  params: CitedParams;
  row: CitedAgreementRow;
  completeMax: number;
  open: boolean;
  onToggle: () => void;
}) {
  const t = useTranslations("cited");
  const name = row.publisher_name ?? row.name;
  const expandable = row.publisher_id != null;
  const dealHref = `/${inst}/deals?tab=read`;

  return (
    <>
      <TableRow className={open ? "bg-[var(--muted)]/20" : undefined}>
        <TableCell>
          {expandable ? (
            <button
              type="button"
              aria-expanded={open}
              onClick={onToggle}
              className="block max-w-56 text-left hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
            >
              <span className="block truncate">{row.name}</span>
              {row.publisher_name && row.publisher_name !== row.name && (
                <span className="block truncate text-xs text-[var(--muted-foreground)]">
                  {row.publisher_name}
                </span>
              )}
            </button>
          ) : (
            <div className="max-w-56">
              <span className="block truncate">{row.name}</span>
              {row.publisher_name && row.publisher_name !== row.name && (
                <span className="block truncate text-xs text-[var(--muted-foreground)]">
                  {row.publisher_name}
                </span>
              )}
            </div>
          )}
        </TableCell>
        <TableCell className="whitespace-nowrap">
          <Badge variant="outline">
            {row.kind === "read_publish"
              ? t("tabs.agreements.kindReadPublish")
              : t("tabs.agreements.kindReadOnly")}
          </Badge>
        </TableCell>
        <TableCell className="text-right tabular-nums">
          {formatInt(row.needs_access_served)}
        </TableCell>
        <TableCell className="text-right tabular-nums">{pct(row.share)}</TableCell>
        <TableCell>
          <Sparkline
            values={row.trend.values}
            ariaLabel={t("tabs.agreements.trendAria", { name })}
          />
        </TableCell>
        <TableCell className="text-right tabular-nums">
          {row.publisher_references > 0 ? formatInt(row.open_references) : "—"}
          {row.publisher_references > 0 && (
            <span className="block text-xs text-[var(--muted-foreground)]">
              {pct(row.open_share)}
            </span>
          )}
        </TableCell>
        <TableCell>
          {row.open_trend ? (
            <div className="flex flex-col items-start gap-0.5">
              <Sparkline
                values={row.open_trend.values}
                ariaLabel={t("tabs.agreements.openTrendAria", { name })}
              />
              <span className="text-xs tabular-nums text-[var(--muted-foreground)]">
                {fmtGrowthPp(growth(row.open_trend, completeMax))}
              </span>
            </div>
          ) : (
            <span className="text-[var(--muted-foreground)]">—</span>
          )}
        </TableCell>
        <TableCell className="text-right tabular-nums">{formatInt(row.citing_works)}</TableCell>
        <TableCell className="text-right tabular-nums">{formatInt(row.faculties)}</TableCell>
        <TableCell className="text-right tabular-nums">{fmtOne(row.median_age)}</TableCell>
        <TableCell className="text-xs">
          {row.deal?.name ? (
            <a
              href={dealHref}
              className="block max-w-40 truncate text-[var(--primary-text)] underline-offset-4 hover:underline"
              title={row.deal.name}
            >
              {row.deal.name}
            </a>
          ) : (
            <span className="text-[var(--muted-foreground)]">{t("tabs.agreements.dealNone")}</span>
          )}
        </TableCell>
      </TableRow>
      {open && expandable && (
        <TableRow className="hover:bg-transparent">
          <TableCell colSpan={11} className="bg-[var(--muted)]/20">
            <PublisherDrawer
              inst={inst}
              params={params}
              publisherId={row.publisher_id ?? undefined}
              publisherName={row.publisher_name ?? row.name}
            />
          </TableCell>
        </TableRow>
      )}
    </>
  );
}

/** Agreements view: how much closed literature each current read
 * agreement serves under the active filters, sorted by the
 * needs-access references it serves. The sort direction flips between
 * descending (default) and ascending. */
export function AgreementsView({
  params,
  update,
  completeMax,
}: {
  params: CitedParams;
  update: UpdateCitedParams;
  completeMax?: number;
}) {
  const t = useTranslations("cited");
  const inst = useInstitution();
  const [dir, setDir] = React.useState<"asc" | "desc">("desc");
  const [openId, setOpenId] = React.useState<number | null>(null);
  const cutoff = completeMax ?? new Date().getFullYear() - 1;
  const agreements = useCitedAgreements(params.filters, params.unit, dir);
  const rows = agreements.data?.rows ?? [];

  return (
    <div>
      <h2 className="max-w-prose text-lg font-semibold">{t("tabs.agreements.question")}</h2>
      <div className="mt-1 flex flex-wrap items-baseline justify-between gap-2">
        <p className="max-w-prose text-sm text-[var(--muted-foreground)]">
          {agreements.data
            ? t("tabs.agreements.servedLine", {
                count: formatInt(agreements.data.served_needs_access),
              })
            : ""}
        </p>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <a
            href={`/${inst}/deals?tab=read`}
            className="text-xs text-[var(--primary-text)] underline-offset-4 hover:underline"
          >
            {t("tabs.agreements.dealsLink")}
          </a>
          <GapCsvButton
            href={citedCsvHref(
              inst,
              "agreements.csv",
              params.filters,
              params.unit,
              dir === "asc" ? "dir=asc" : undefined,
            )}
          />
        </div>
      </div>
      <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
        {t("tabs.agreements.caption")}
      </p>

      <Card className="relative mt-4 overflow-hidden">
        <LoadingBar active={agreements.isFetching && !agreements.isPending} />
        <CardContent className="px-0 pt-0">
          {agreements.isPending && (
            <div className="px-4 py-3">
              <ListSkeletonRows rows={6} />
            </div>
          )}
          {agreements.isError && (
            <div className="px-4 py-3">
              <CitedError error={agreements.error} retry={() => agreements.refetch()} />
            </div>
          )}
          {agreements.data && rows.length === 0 && (
            <CitedEmpty
              message={t("tabs.agreements.empty")}
              hasFilters={hasActiveCitedFilters(params)}
              onClear={() => update({ filters: {} })}
            />
          )}
          {agreements.data && rows.length > 0 && (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead hint={t("tabs.agreements.colAgreementHint")}>
                    {t("tabs.agreements.colAgreement")}
                  </TableHead>
                  <TableHead hint={t("tabs.agreements.colKindHint")}>
                    {t("tabs.agreements.colKind")}
                  </TableHead>
                  <TableHead
                    className="text-right"
                    aria-sort={dir === "asc" ? "ascending" : "descending"}
                  >
                    <SortHead
                      label={t("tabs.agreements.colServed")}
                      hint={t("tabs.agreements.servedHint")}
                      direction={dir}
                      natural="desc"
                      onClick={() => setDir((d) => (d === "desc" ? "asc" : "desc"))}
                    />
                  </TableHead>
                  <TableHead className="text-right" hint={t("tabs.agreements.colShareHint")}>
                    {t("tabs.agreements.colShare")}
                  </TableHead>
                  <TableHead hint={t("tabs.agreements.colTrendHint")}>
                    {t("tabs.agreements.colTrend")}
                  </TableHead>
                  <TableHead className="text-right" hint={t("tabs.agreements.colOpenHint")}>
                    {t("tabs.agreements.colOpen")}
                  </TableHead>
                  <TableHead hint={t("tabs.agreements.colOpenTrendHint")}>
                    {t("tabs.agreements.colOpenTrend")}
                  </TableHead>
                  <TableHead className="text-right" hint={t("tabs.agreements.colCitingHint")}>
                    {t("tabs.agreements.colCiting")}
                  </TableHead>
                  <TableHead className="text-right" hint={t("tabs.agreements.colFacultiesHint")}>
                    {t("tabs.agreements.colFaculties")}
                  </TableHead>
                  <TableHead className="text-right" hint={t("tabs.agreements.colAgeHint")}>
                    {t("tabs.agreements.colAge")}
                  </TableHead>
                  <TableHead hint={t("tabs.agreements.colDealHint")}>
                    {t("tabs.agreements.colDeal")}
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <AgreementRow
                    key={row.id}
                    inst={inst}
                    params={params}
                    row={row}
                    completeMax={cutoff}
                    open={openId === row.id}
                    onToggle={() => setOpenId((current) => (current === row.id ? null : row.id))}
                  />
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

export default AgreementsView;
