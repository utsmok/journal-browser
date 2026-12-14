"use client";

import { ChevronDown, ChevronRight } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import { ScenarioPanel, type ScenarioQuickPick } from "@/components/cited/scenario-panel";
import { CitedEmpty, CitedError, publisherRowLabel } from "@/components/cited/shared";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Card, CardContent } from "@/components/ui/card";
import { Hint } from "@/components/ui/hint";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useCitedJournals, useCitedPublishers } from "@/hooks/use-api";
import type { CitedSummaryResponse } from "@/lib/api";
import type { components } from "@/lib/api-types";
import { formatInt } from "@/lib/format";

type CitedAccessKind = components["schemas"]["CitedAccessKind"];
type CitedPublisherRow = components["schemas"]["CitedPublisherRow"];
type CitedJournalRow = components["schemas"]["CitedJournalRow"];

function accessKind(rows: CitedAccessKind[], kind: CitedAccessKind["kind"]): CitedAccessKind {
  return (
    rows.find((row) => row.kind === kind) ?? {
      kind,
      references: 0,
      needs_access: 0,
      read_covered: 0,
      uncovered: 0,
    }
  );
}

/** Section heading with the shared caption style. */
function GapSection({
  id,
  title,
  caption,
  children,
}: {
  id: string;
  title: string;
  caption?: string;
  children: React.ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="mt-8">
      <h2 id={id} className="text-base font-semibold">
        {title}
      </h2>
      {caption && (
        <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">{caption}</p>
      )}
      {children}
    </section>
  );
}

/** The serial journals of one expanded publisher, fetched only while the
 * row is open (the journals hook has no enabled flag of its own). */
function GapJournals({
  publisherId,
  filters,
  unit,
}: {
  publisherId: string;
  filters: CitedParams["filters"];
  unit: CitedParams["unit"];
}) {
  const t = useTranslations("cited");
  const params = React.useMemo(
    () => ({ ...filters, kind: ["serial"], read: "no" as const, pub: [publisherId] }),
    [filters, publisherId],
  );
  const journals = useCitedJournals(params, unit, { sort: "uncovered", dir: "desc" });

  return (
    <div className="relative">
      <LoadingBar active={journals.isFetching && !journals.isPending} />
      {journals.isPending && <ListSkeletonRows rows={3} />}
      {journals.isError && <CitedError error={journals.error} retry={() => journals.refetch()} />}
      {journals.data && journals.data.rows.length === 0 && (
        <p className="text-sm text-[var(--muted-foreground)]">{t("tabs.gaps.journalsEmpty")}</p>
      )}
      {journals.data && journals.data.rows.length > 0 && (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead hint={t("tabs.gaps.journalColHint")}>
                {t("tabs.gaps.journalCol")}
              </TableHead>
              <TableHead className="text-right" hint={t("tabs.gaps.colUncoveredHint")}>
                {t("tabs.gaps.colUncovered")}
              </TableHead>
              <TableHead hint={t("tabs.gaps.journalReadColHint")}>
                {t("tabs.gaps.journalReadCol")}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {journals.data.rows.map((journal: CitedJournalRow) => (
              <TableRow key={journal.source_id}>
                <TableCell className="max-w-72 truncate">
                  {journal.name ?? journal.issn_l ?? journal.source_id}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatInt(journal.needs_access_uncovered)}
                </TableCell>
                <TableCell className="text-xs text-[var(--muted-foreground)]">
                  {journal.read_deal_name ?? t("tabs.gaps.journalReadNone")}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {journals.data && journals.data.total > journals.data.rows.length && (
        <p className="mt-2 text-xs text-[var(--muted-foreground)]">
          {t("tabs.gaps.journalsCapped", {
            shown: journals.data.rows.length,
            total: journals.data.total,
          })}
        </p>
      )}
    </div>
  );
}

/** One publisher row of section 1; expanded, it loads the publisher's
 * serial journals without read access. */
function GapPublisherRow({ params, row }: { params: CitedParams; row: CitedPublisherRow }) {
  const t = useTranslations("cited");
  const [open, setOpen] = React.useState(false);
  const name = publisherRowLabel(row.publisher_id, row.publisher_name, t);
  const expandable = row.publisher_id != null;
  // The publishers endpoint names every read agreement serving any
  // reference of this publisher; a non-empty list means the cited
  // serials sit outside those collections.
  const agreements = row.read_agreements ?? [];

  return (
    <>
      <TableRow className={open ? "bg-[var(--muted)]/20" : undefined}>
        <TableCell>
          {expandable ? (
            <button
              type="button"
              aria-expanded={open}
              onClick={() => setOpen((v) => !v)}
              className="inline-flex items-center gap-1.5 text-left hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
            >
              {open ? (
                <ChevronDown aria-hidden className="size-3.5 shrink-0" />
              ) : (
                <ChevronRight aria-hidden className="size-3.5 shrink-0" />
              )}
              <span className="max-w-64 truncate">{name}</span>
              <span className="sr-only">{t("tabs.gaps.expandAria", { name })}</span>
            </button>
          ) : (
            <span className="max-w-64 truncate">{name}</span>
          )}
        </TableCell>
        <TableCell className="text-right tabular-nums">
          {formatInt(row.needs_access_uncovered)}
        </TableCell>
        <TableCell className="text-right tabular-nums">{formatInt(row.needs_access)}</TableCell>
        <TableCell className="text-right tabular-nums">{formatInt(row.references)}</TableCell>
        <TableCell className="text-xs">
          {agreements.length > 0 ? (
            <Hint
              content={t("tabs.gaps.readHasTitle", {
                names: agreements.map((agreement) => agreement.name ?? "").join(", "),
              })}
            >
              <span>{t("tabs.gaps.readHas")}</span>
            </Hint>
          ) : (
            t("tabs.gaps.readNone")
          )}
        </TableCell>
      </TableRow>
      {open && expandable && (
        <TableRow className="hover:bg-transparent">
          <TableCell colSpan={5} className="bg-[var(--muted)]/20">
            <GapJournals
              publisherId={row.publisher_id as string}
              filters={params.filters}
              unit={params.unit}
            />
          </TableCell>
        </TableRow>
      )}
    </>
  );
}

/** Gaps view: which serials, publishers and books without read access do
 * our researchers cite most, and what would a new agreement cover?
 * Section 1 ranks publishers of serial references without read access;
 * sections 2 and 3 carry the books and the not-attributable references;
 * the scenario panel turns the first list into a deal scenario. */
export function GapsView({
  params,
  update,
  summary,
}: {
  params: CitedParams;
  update: UpdateCitedParams;
  summary: CitedSummaryResponse | undefined;
}) {
  const t = useTranslations("cited");

  const serialFilters = React.useMemo(
    () => ({ ...params.filters, kind: ["serial"], read: "no" as const }),
    [params.filters],
  );
  const publishers = useCitedPublishers(serialFilters, params.unit, {
    sort: "uncovered",
    dir: "desc",
  });

  const rows = React.useMemo(() => publishers.data?.rows ?? [], [publishers.data?.rows]);
  const quickPicks: ScenarioQuickPick[] = React.useMemo(
    () =>
      rows
        .filter((row) => row.publisher_id != null && row.needs_access_uncovered > 0)
        .slice(0, 15)
        .map((row) => ({
          id: row.publisher_id as string,
          name: publisherRowLabel(row.publisher_id, row.publisher_name, t),
          uncovered: row.needs_access_uncovered,
        })),
    [rows, t],
  );

  const access = summary?.access ?? [];
  const book = accessKind(access, "book");
  const repository = accessKind(access, "repository");
  const unknown = accessKind(access, "unknown");
  const notAttributableNeeds = repository.needs_access + unknown.needs_access;

  return (
    <div>
      <h2 className="max-w-prose text-lg font-semibold">{t("tabs.gaps.question")}</h2>

      <GapSection
        id="cited-gaps-serial-title"
        title={t("tabs.gaps.serialTitle")}
        caption={t("tabs.gaps.serialCaption")}
      >
        <div className="relative mt-3 overflow-hidden rounded-[var(--radius)] border border-[var(--border)]">
          <LoadingBar active={publishers.isFetching && !publishers.isPending} />
          <Card className="rounded-none border-0 shadow-none">
            <CardContent className="px-0 pt-0">
              {publishers.isPending && (
                <div className="px-4 py-3">
                  <ListSkeletonRows rows={6} />
                </div>
              )}
              {publishers.isError && (
                <div className="px-4 py-3">
                  <CitedError error={publishers.error} retry={() => publishers.refetch()} />
                </div>
              )}
              {publishers.data && rows.length === 0 && (
                <CitedEmpty
                  message={t("tabs.gaps.serialEmpty")}
                  hasFilters={hasActiveCitedFilters(params)}
                  onClear={() => update({ filters: {} })}
                />
              )}
              {publishers.data && rows.length > 0 && (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead hint={t("tabs.gaps.colPublisherHint")}>
                        {t("tabs.gaps.colPublisher")}
                      </TableHead>
                      <TableHead className="text-right" hint={t("tabs.gaps.colUncoveredHint")}>
                        {t("tabs.gaps.colUncovered")}
                      </TableHead>
                      <TableHead className="text-right" hint={t("tabs.gaps.colNeedsHint")}>
                        {t("tabs.gaps.colNeeds")}
                      </TableHead>
                      <TableHead className="text-right" hint={t("tabs.gaps.colRefsHint")}>
                        {t("tabs.gaps.colRefs")}
                      </TableHead>
                      <TableHead hint={t("tabs.gaps.colReadHint")}>
                        {t("tabs.gaps.colRead")}
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows.map((row) => (
                      <GapPublisherRow
                        key={row.publisher_id ?? row.publisher_name ?? "unknown"}
                        params={params}
                        row={row}
                      />
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </div>
      </GapSection>

      <div className="mt-4 grid gap-3 lg:grid-cols-2">
        <Card>
          <CardContent className="pt-6">
            <h3 className="text-sm font-semibold">{t("tabs.gaps.booksTitle")}</h3>
            <p className="mt-1.5 text-sm">
              {summary
                ? t("tabs.gaps.booksLine", {
                    needs: formatInt(book.needs_access),
                    uncovered: formatInt(book.uncovered),
                  })
                : "—"}
            </p>
            <p className="mt-1.5 text-xs text-[var(--muted-foreground)]">
              {t("tabs.gaps.booksNote")}
            </p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="pt-6">
            <h3 className="text-sm font-semibold">{t("tabs.gaps.unattrTitle")}</h3>
            <p className="mt-1.5 text-sm">
              {summary
                ? t("tabs.gaps.unattrLine", {
                    needs: formatInt(notAttributableNeeds),
                    uncovered: formatInt(repository.uncovered + unknown.uncovered),
                  })
                : "—"}
            </p>
            <p className="mt-1.5 text-xs text-[var(--muted-foreground)]">
              {t("tabs.gaps.unattrExplain")}
            </p>
          </CardContent>
        </Card>
      </div>

      <ScenarioPanel params={params} update={update} quickPicks={quickPicks} />
    </div>
  );
}

export default GapsView;
