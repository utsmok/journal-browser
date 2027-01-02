"use client";

import { useTranslations } from "next-intl";
import Link from "next/link";
import * as React from "react";

import { CardPager } from "@/components/card-pager";
import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import {
  CitedEmpty,
  CitedError,
  fmtOne,
  needsDefKey,
  OaBar,
  OaLegend,
  pct,
  publisherRowLabel,
  sourceTypeLabel,
  useCitedOaLabels,
  useCitedUnitLabels,
} from "@/components/cited/shared";
import { GapCsvButton } from "@/components/gap-csv-button";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { SortHead } from "@/components/ui/sort-head";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Sparkline } from "@/components/charts/sparkline";
import { useCitedJournals, type CitedPage } from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import { citedCsvHref, type CitedJournalRow } from "@/lib/api";
import { formatInt } from "@/lib/format";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 50;

type SortKey = "uncovered" | "needs" | "references" | "share" | "deal" | "breadth" | "age" | "name";

const SOURCE_TYPE_PILLS: Array<{ id: string; labelKey: string; stype: string[] | undefined }> = [
  { id: "all", labelKey: "tabs.journals.filterAll", stype: undefined },
  { id: "journal", labelKey: "tabs.journals.filterJournal", stype: ["journal"] },
  {
    id: "books",
    labelKey: "tabs.journals.filterBooks",
    stype: ["conference", "book series", "ebook platform"],
  },
  { id: "repo", labelKey: "tabs.journals.filterRepo", stype: ["repository"] },
];

function stypeMatches(current: string[] | undefined, target: string[] | undefined): boolean {
  if (!target) return !current || current.length === 0;
  return (
    current != null &&
    current.length === target.length &&
    target.every((value) => current.includes(value))
  );
}

/** API default direction for a sort key: name rises, counts fall. */
function defaultDir(sort: SortKey): "asc" | "desc" {
  return sort === "name" ? "asc" : "desc";
}

type Column = { key: SortKey; label: string; hint: string; numeric?: boolean };

/** Header cell around the shared sort button: `aria-sort` and the numeric
 * alignment stay on the `th`; the first click uses the column's natural
 * direction (name rises, counts fall). */
function SortTh({
  column,
  sort,
  dir,
  onSort,
}: {
  column: Column;
  sort: SortKey;
  dir: "asc" | "desc";
  onSort: (sort: SortKey, dir: "asc" | "desc") => void;
}) {
  const active = sort === column.key;
  const natural = defaultDir(column.key);
  return (
    <TableHead
      aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : "none"}
      className={column.numeric ? "text-right" : undefined}
    >
      <SortHead
        label={column.label}
        hint={column.hint}
        direction={active ? dir : null}
        natural={natural}
        onClick={() => onSort(column.key, active ? (dir === "asc" ? "desc" : "asc") : natural)}
      />
    </TableHead>
  );
}

/** The current deal behind a row's journals, with its end year. */
function DealNote({ deal }: { deal: CitedJournalRow["deal"] }) {
  if (!deal?.name) return <span className="text-[var(--muted-foreground)]">—</span>;
  return (
    <span title={deal.end_year != null ? `${deal.name} · ${deal.end_year}` : deal.name}>
      {deal.name}
      {deal.end_year != null && (
        <span className="text-[var(--muted-foreground)]"> · {deal.end_year}</span>
      )}
    </span>
  );
}

/** Share in the selection divided by the share across the university,
 * as "1.8x"; null means the API sent no value. */
function relShare(value: number | null | undefined): string {
  return value == null ? "—" : `${value.toFixed(1)}x`;
}

/** Per-year references of one row, as a bare sparkline. */
function SparklineCell({ row }: { row: CitedJournalRow }) {
  const t = useTranslations("cited");
  return (
    <Sparkline
      values={row.trend.values}
      ariaLabel={t("tabs.journals.trendAria", { name: row.name ?? row.source_id })}
    />
  );
}

/** Journals tab: one row per source of the filtered references, with the
 * OA split, deal coverage and a per-year sparkline. Sort and direction
 * live in the URL (`sort`, `dir`). */
export function JournalsTab({
  params,
  update,
  provisional = false,
}: {
  params: CitedParams;
  update: UpdateCitedParams;
  /** Metadata backfill still running: hide the trend sparkline. */
  provisional?: boolean;
}) {
  const t = useTranslations("cited");
  const inst = useInstitution();
  const unitLabels = useCitedUnitLabels();
  const oaLabels = useCitedOaLabels();

  const sort: SortKey = (params.sort ?? "uncovered") as SortKey;
  const dir = params.dir ?? defaultDir(sort);
  const [offset, setOffset] = React.useState(0);
  React.useEffect(() => {
    setOffset(0);
  }, [params]);

  const page: CitedPage = { sort, dir, offset, limit: PAGE_SIZE };
  const journals = useCitedJournals(params.filters, params.unit, page);

  const rows = journals.data?.rows ?? [];
  const total = journals.data?.total ?? 0;
  const unit = unitLabels[params.unit];
  const unitHead = unit.charAt(0).toUpperCase() + unit.slice(1);
  const showRelShare = (params.filters.units?.length ?? 0) > 0;

  const onSort = (nextSort: SortKey, nextDir: "asc" | "desc") =>
    update({
      sort: nextSort === "uncovered" ? undefined : nextSort,
      dir: nextDir === defaultDir(nextSort) ? undefined : nextDir,
    });

  const columns: Column[] = [
    {
      key: "name",
      label: t("tabs.journals.nameHead"),
      hint: t("tabs.journals.nameHeadHint"),
    },
    {
      key: "references",
      label: t("tabs.journals.refsHead", { unit: unitHead }),
      hint: t("tabs.journals.refsHeadHint"),
      numeric: true,
    },
    {
      key: "uncovered",
      label: t("tabs.journals.uncoveredHead"),
      hint: t("tabs.journals.uncoveredHeadHint"),
      numeric: true,
    },
    {
      key: "needs",
      label: t("tabs.journals.needsHead"),
      hint: t("tabs.journals.needsHeadHint"),
      numeric: true,
    },
    {
      key: "deal",
      label: t("tabs.journals.dealHead"),
      hint: t("tabs.journals.dealHeadHint"),
      numeric: true,
    },
    // The breadth sort key counts distinct citing works.
    {
      key: "breadth",
      label: t("tabs.journals.citingWorksHead"),
      hint: t("tabs.journals.citingWorksHeadHint"),
      numeric: true,
    },
    {
      key: "age",
      label: t("tabs.journals.ageHead"),
      hint: t("tabs.journals.ageHeadHint"),
      numeric: true,
    },
  ];

  const journalsCsvHref = citedCsvHref(inst, "journals.csv", params.filters, params.unit);
  const num = "text-right tabular-nums";

  return (
    <div>
      <section aria-labelledby="cited-journals-title">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="cited-journals-title" className="text-base font-semibold">
            {t("tabs.journals.title")}
          </h2>
          <GapCsvButton href={journalsCsvHref} />
        </div>
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("tabs.journals.csvNote")}</p>

        <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
          <div
            className="flex flex-wrap items-center gap-1.5"
            role="group"
            aria-label={t("tabs.journals.filterGroupAria")}
          >
            {SOURCE_TYPE_PILLS.map((pill) => {
              const active = stypeMatches(params.filters.stype, pill.stype);
              return (
                <button
                  key={pill.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() =>
                    update({
                      filters: {
                        ...params.filters,
                        stype: pill.stype,
                      },
                    })
                  }
                  className={cn(
                    "rounded-full border px-3 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]",
                    active
                      ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                      : "border-[var(--border)] bg-[var(--card)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]",
                  )}
                >
                  {t(pill.labelKey)}
                </button>
              );
            })}
          </div>
          <OaLegend compact />
        </div>

        <Card className="relative mt-3 overflow-hidden">
          <LoadingBar active={journals.isFetching && !journals.isPending} />
          <CardContent className="pt-6">
            {journals.isPending && <ListSkeletonRows rows={8} />}
            {journals.isError && (
              <CitedError error={journals.error} retry={() => journals.refetch()} />
            )}
            {journals.data && rows.length === 0 && (
              <CitedEmpty
                message={t("tabs.journals.empty")}
                hasFilters={hasActiveCitedFilters(params)}
                onClear={() => update({ filters: {} })}
              />
            )}
            {journals.data && rows.length > 0 && (
              <>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <SortTh column={columns[0]} sort={sort} dir={dir} onSort={onSort} />
                      <TableHead hint={t("tabs.journals.publisherHeadHint")}>
                        {t("tabs.journals.publisherHead")}
                      </TableHead>
                      {showRelShare && (
                        <TableHead className="text-right" hint={t("tabs.journals.relShareTitle")}>
                          {t("tabs.journals.relShareHead")}
                        </TableHead>
                      )}
                      {columns.slice(1, 5).map((column) => (
                        <SortTh
                          key={column.key}
                          column={column}
                          sort={sort}
                          dir={dir}
                          onSort={onSort}
                        />
                      ))}
                      <TableHead hint={t("tabs.journals.readTitle")}>
                        {t("tabs.journals.readHead")}
                      </TableHead>
                      <TableHead hint={t("tabs.journals.oaHeadHint")}>
                        {t("tabs.journals.oaHead")}
                      </TableHead>
                      <SortTh column={columns[5]} sort={sort} dir={dir} onSort={onSort} />
                      <TableHead className="text-right" hint={t("tabs.journals.authorsHeadHint")}>
                        {t("tabs.journals.authorsHead")}
                      </TableHead>
                      <SortTh column={columns[6]} sort={sort} dir={dir} onSort={onSort} />
                      {!provisional && (
                        <TableHead hint={t("tabs.journals.trendHeadHint")}>
                          {t("tabs.journals.trendHead")}
                        </TableHead>
                      )}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows.map((row) => {
                      const name = row.name ?? row.source_id;
                      return (
                        <TableRow key={row.source_id}>
                          <TableCell className="max-w-72">
                            {row.in_app && row.issn_l ? (
                              <Link
                                href={`/${inst}/journals/${row.issn_l}`}
                                className="font-medium underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
                              >
                                {name}
                              </Link>
                            ) : (
                              name
                            )}
                            {row.source_type && row.source_type !== "journal" && (
                              <Badge variant="muted" className="ml-2 text-[10px] font-normal">
                                {sourceTypeLabel(row.source_type, t)}
                              </Badge>
                            )}
                          </TableCell>
                          <TableCell className="max-w-52 truncate text-[var(--muted-foreground)]">
                            {publisherRowLabel(row.publisher_id, row.publisher_name, t)}
                          </TableCell>
                          {showRelShare && (
                            <TableCell className={num}>{relShare(row.relative_share)}</TableCell>
                          )}
                          <TableCell className={num}>
                            {formatInt(row.references)}
                            <span className="ml-1 text-[var(--muted-foreground)]">
                              {pct(row.share)}
                            </span>
                          </TableCell>
                          <TableCell className={num}>
                            {formatInt(row.needs_access_uncovered)}
                            <span className="ml-1 text-[var(--muted-foreground)]">
                              {pct(row.needs_access_uncovered_share)}
                            </span>
                          </TableCell>
                          <TableCell className={num}>
                            {formatInt(row.needs_access)}
                            <span className="ml-1 text-[var(--muted-foreground)]">
                              {pct(row.needs_access_share)}
                            </span>
                          </TableCell>
                          <TableCell className={cn(num, "max-w-40 truncate")}>
                            <DealNote deal={row.deal} />
                            <span className="ml-1 text-[var(--muted-foreground)]">
                              {pct(row.in_deal_share)}
                            </span>
                          </TableCell>
                          <TableCell className={cn(num, "max-w-40 truncate")}>
                            {row.read_deal_name ? (
                              <span title={row.read_deal_name}>{row.read_deal_name}</span>
                            ) : row.in_read_share > 0 ? (
                              pct(row.in_read_share)
                            ) : (
                              <span className="text-[var(--muted-foreground)]">—</span>
                            )}
                          </TableCell>
                          <TableCell className="w-28">
                            <OaBar split={row.oa} labels={oaLabels} />
                          </TableCell>
                          <TableCell className={num}>{formatInt(row.citing_works)}</TableCell>
                          <TableCell className={num}>{formatInt(row.citing_authors)}</TableCell>
                          <TableCell className={num}>{fmtOne(row.median_age)}</TableCell>
                          {!provisional && (
                            <TableCell>
                              <SparklineCell row={row} />
                            </TableCell>
                          )}
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
                {total > PAGE_SIZE && (
                  <div className="mt-3">
                    <CardPager
                      page={Math.floor(offset / PAGE_SIZE) + 1}
                      pages={Math.max(1, Math.ceil(total / PAGE_SIZE))}
                      total={total}
                      onPage={(p) => setOffset((p - 1) * PAGE_SIZE)}
                      isFetching={journals.isFetching}
                      label={t("publishers.pagerLabel")}
                    />
                  </div>
                )}
                <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                  {t("tabs.journals.caption", { unit })} {t("shared.needDefsPrefix")}{" "}
                  {t(`shared.needDefs.${needsDefKey(params.filters.need)}`)}
                </p>
              </>
            )}
          </CardContent>
        </Card>
      </section>
    </div>
  );
}

export default JournalsTab;
