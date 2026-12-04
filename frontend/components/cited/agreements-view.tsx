"use client";

import { ArrowDown, ArrowUp } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { Sparkline } from "@/components/charts/sparkline";
import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import { PublisherDrawer } from "@/components/cited/publisher-drawer";
import { CitedEmpty, CitedError, fmtOne, pct } from "@/components/cited/shared";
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

/** One agreement row; expanded, it opens the publisher drawer for the
 * agreement's publisher. */
function AgreementRow({
  inst,
  params,
  row,
  open,
  onToggle,
}: {
  inst: string;
  params: CitedParams;
  row: CitedAgreementRow;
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
        <TableCell className="max-w-56">
          {expandable ? (
            <button
              type="button"
              aria-expanded={open}
              onClick={onToggle}
              className="text-left hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
            >
              <span className="block truncate">{row.name}</span>
              {row.publisher_name && row.publisher_name !== row.name && (
                <span className="block truncate text-xs text-[var(--muted-foreground)]">
                  {row.publisher_name}
                </span>
              )}
            </button>
          ) : (
            <>
              <span className="block truncate">{row.name}</span>
              {row.publisher_name && row.publisher_name !== row.name && (
                <span className="block truncate text-xs text-[var(--muted-foreground)]">
                  {row.publisher_name}
                </span>
              )}
            </>
          )}
        </TableCell>
        <TableCell>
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
        <TableCell className="text-right tabular-nums">{formatInt(row.citing_works)}</TableCell>
        <TableCell className="text-right tabular-nums">{formatInt(row.faculties)}</TableCell>
        <TableCell className="text-right tabular-nums">{fmtOne(row.median_age)}</TableCell>
        <TableCell className="max-w-48 text-xs">
          {row.deal?.name ? (
            <a
              href={dealHref}
              className="truncate text-[var(--primary-text)] underline-offset-4 hover:underline"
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
          <TableCell colSpan={9} className="bg-[var(--muted)]/20">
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
}: {
  params: CitedParams;
  update: UpdateCitedParams;
}) {
  const t = useTranslations("cited");
  const inst = useInstitution();
  const [dir, setDir] = React.useState<"asc" | "desc">("desc");
  const [openId, setOpenId] = React.useState<number | null>(null);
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
          <GapCsvButton href={citedCsvHref(inst, "agreements.csv", params.filters, params.unit)} />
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
                  <TableHead>{t("tabs.agreements.colAgreement")}</TableHead>
                  <TableHead>{t("tabs.agreements.colKind")}</TableHead>
                  <TableHead className="text-right">
                    <button
                      type="button"
                      onClick={() => setDir((d) => (d === "desc" ? "asc" : "desc"))}
                      className="inline-flex items-center gap-1 hover:text-[var(--foreground)]"
                    >
                      {t("tabs.agreements.colServed")}
                      {dir === "asc" ? (
                        <ArrowUp aria-hidden className="size-3.5" />
                      ) : (
                        <ArrowDown aria-hidden className="size-3.5" />
                      )}
                    </button>
                  </TableHead>
                  <TableHead className="text-right">{t("tabs.agreements.colShare")}</TableHead>
                  <TableHead>{t("tabs.agreements.colTrend")}</TableHead>
                  <TableHead className="text-right">{t("tabs.agreements.colCiting")}</TableHead>
                  <TableHead className="text-right">{t("tabs.agreements.colFaculties")}</TableHead>
                  <TableHead className="text-right">{t("tabs.agreements.colAge")}</TableHead>
                  <TableHead>{t("tabs.agreements.colDeal")}</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => (
                  <AgreementRow
                    key={row.id}
                    inst={inst}
                    params={params}
                    row={row}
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
