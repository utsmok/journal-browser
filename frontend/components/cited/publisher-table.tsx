"use client";

import { ChevronDown, ChevronRight } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import { PublisherDrawer } from "@/components/cited/publisher-drawer";
import {
  CitedEmpty,
  CitedError,
  fmtGrowthPp,
  fmtOne,
  needsDefKey,
  NO_PUBLISHER_ID,
  OaBar,
  OaLegend,
  pct,
  publisherRowLabel,
  useCitedOaLabels,
  useCitedUnitLabels,
} from "@/components/cited/shared";
import { Card, CardContent } from "@/components/ui/card";
import { CardPager } from "@/components/card-pager";
import { Hint } from "@/components/ui/hint";
import { SortHead } from "@/components/ui/sort-head";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Sparkline } from "@/components/charts/sparkline";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { displayPublisherName } from "@/lib/deal-links";
import { formatInt } from "@/lib/format";
import { useCitedPublishers } from "@/hooks/use-api";

const PAGE_SIZE = 50;

type SortKey =
  | "name"
  | "references"
  | "uncovered"
  | "needs"
  | "deal"
  | "breadth"
  | "age"
  | "growth";

const SORT_LABEL_KEYS: Record<SortKey, string> = {
  name: "publishers.columns.publisher",
  references: "",
  uncovered: "publishers.columns.uncovered",
  needs: "publishers.columns.needs",
  deal: "publishers.columns.inDeal",
  breadth: "publishers.columns.breadth",
  age: "publishers.columns.medianAge",
  growth: "publishers.columns.growth",
};

/** Explainer key of each sortable column; the references column has no
 * label key of its own, its header shows the counting unit. */
const SORT_HINT_KEYS: Record<SortKey, string> = {
  name: "publishers.columns.publisherHint",
  references: "publishers.columns.referencesHint",
  uncovered: "publishers.columns.uncoveredHint",
  needs: "publishers.columns.needsHint",
  deal: "publishers.columns.inDealHint",
  breadth: "publishers.columns.breadthHint",
  age: "publishers.columns.medianAgeHint",
  growth: "publishers.columns.growthTitle",
};

/** The publishers tab: one row per top publisher with its open access
 * split and deal coverage. Expanding a row shows its imprints; expanding
 * an imprint loads the publisher drawer. */
export function PublisherTable({
  inst,
  params,
  update,
  provisional = false,
}: {
  inst: string;
  params: CitedParams;
  update: UpdateCitedParams;
  /** Metadata backfill still running: hide growth and sparklines, whose
   * shapes are not meaningful yet. */
  provisional?: boolean;
}) {
  const t = useTranslations("cited");
  const oaLabels = useCitedOaLabels();
  const unitLabels = useCitedUnitLabels();

  const [offset, setOffset] = React.useState(0);
  const [openPublisher, setOpenPublisher] = React.useState<string | null>(null);
  const [drawerPublisher, setDrawerPublisher] = React.useState<string | null>(null);
  const [openImprint, setOpenImprint] = React.useState<string | null>(null);

  // The page state follows the URL state: any new filter or sort restarts paging.
  React.useEffect(() => {
    setOffset(0);
  }, [params]);

  const activeSort = params.sort ?? "uncovered";
  const page = React.useMemo(
    () => ({ sort: activeSort, dir: params.dir, offset, limit: PAGE_SIZE }),
    [activeSort, params.dir, offset],
  );
  const list = useCitedPublishers(params.filters, params.unit, page);

  const unitWord = unitLabels[params.unit];
  const columnLabel = (key: SortKey): string =>
    key === "references"
      ? unitWord.charAt(0).toUpperCase() + unitWord.slice(1)
      : t(SORT_LABEL_KEYS[key]);

  const onSort = (next: { sort: string; dir: "asc" | "desc" }) => update(next);

  const rows = list.data?.rows ?? [];
  const total = list.data?.total ?? 0;
  const colSpan = provisional ? 9 : 11;

  const ariaSort = (key: SortKey) =>
    activeSort === key ? (params.dir === "asc" ? "ascending" : "descending") : "none";

  /** The shared sort button with this column's label and explainer; the
   * first click uses the column's natural direction (name rises, counts
   * fall). */
  const sortHead = (key: SortKey) => {
    const active = activeSort === key;
    const natural: "asc" | "desc" = key === "name" ? "asc" : "desc";
    return (
      <SortHead
        label={columnLabel(key)}
        hint={t(SORT_HINT_KEYS[key])}
        direction={active ? (params.dir ?? natural) : null}
        natural={natural}
        onClick={() =>
          onSort({ sort: key, dir: active ? (params.dir === "asc" ? "desc" : "asc") : natural })
        }
      />
    );
  };

  return (
    <Card className="relative overflow-hidden">
      <CardContent className="pt-6">
        <LoadingBar active={list.isFetching && !list.isPending} />
        <p className="text-xs text-[var(--muted-foreground)]">
          {t("publishers.caption", {
            unit: unitWord,
            needDef: t(`shared.needDefs.${needsDefKey(params.filters.need)}`),
          })}
        </p>

        {list.isPending && <ListSkeletonRows rows={8} />}
        {list.isError && <CitedError error={list.error} retry={() => list.refetch()} />}
        {list.data && rows.length === 0 && (
          <CitedEmpty
            message={t("publishers.empty")}
            hasFilters={hasActiveCitedFilters(params)}
            onClear={() => update({ filters: {} })}
          />
        )}

        {list.data && rows.length > 0 && (
          <>
            <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
              <div className="inline-flex rounded-[var(--radius)] border border-[var(--border)] bg-[var(--muted)]/40 p-0.5">
                <button
                  type="button"
                  onClick={() => update({ sort: "uncovered", dir: "desc" })}
                  aria-pressed={activeSort === "uncovered"}
                  className={`rounded-[calc(var(--radius)-2px)] px-2.5 py-1 text-xs font-medium transition-colors ${
                    activeSort === "uncovered"
                      ? "bg-[var(--card)] text-[var(--foreground)] shadow-sm"
                      : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                  }`}
                >
                  {t("publishers.viewUncovered")}
                </button>
                <button
                  type="button"
                  onClick={() => update({ sort: "needs", dir: "desc" })}
                  aria-pressed={activeSort === "needs"}
                  className={`rounded-[calc(var(--radius)-2px)] px-2.5 py-1 text-xs font-medium transition-colors ${
                    activeSort === "needs"
                      ? "bg-[var(--card)] text-[var(--foreground)] shadow-sm"
                      : "text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                  }`}
                >
                  {t("publishers.viewAllClosed")}
                </button>
              </div>
              <OaLegend compact />
            </div>
            <Table className="mt-3">
              <TableHeader>
                <TableRow>
                  <TableHead aria-sort={ariaSort("name")}>{sortHead("name")}</TableHead>
                  <TableHead aria-sort={ariaSort("references")} className="text-right">
                    {sortHead("references")}
                  </TableHead>
                  <TableHead aria-sort={ariaSort("uncovered")} className="text-right">
                    {sortHead("uncovered")}
                  </TableHead>
                  <TableHead aria-sort={ariaSort("needs")} className="text-right">
                    {sortHead("needs")}
                  </TableHead>
                  <TableHead aria-sort={ariaSort("deal")} className="text-right">
                    {sortHead("deal")}
                  </TableHead>
                  <TableHead hint={t("publishers.columns.readTitle")}>
                    {t("publishers.columns.read")}
                  </TableHead>
                  <TableHead hint={t("publishers.columns.oaSplitHint")}>
                    {t("publishers.columns.oaSplit")}
                  </TableHead>
                  <TableHead aria-sort={ariaSort("breadth")} className="text-right">
                    {sortHead("breadth")}
                  </TableHead>
                  <TableHead aria-sort={ariaSort("age")} className="text-right">
                    {sortHead("age")}
                  </TableHead>
                  {!provisional && (
                    <TableHead aria-sort={ariaSort("growth")} className="text-right">
                      {sortHead("growth")}
                    </TableHead>
                  )}
                  {!provisional && (
                    <TableHead hint={t("publishers.columns.trendHint")}>
                      {t("publishers.columns.trend")}
                    </TableHead>
                  )}
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => {
                  const publisherKey = row.publisher_id ?? "none";
                  const name = publisherRowLabel(row.publisher_id, row.publisher_name, t);
                  const bundle = row.publisher_id === NO_PUBLISHER_ID;
                  const open = openPublisher === publisherKey;
                  const drawerOpen = drawerPublisher === publisherKey;
                  return (
                    <React.Fragment key={publisherKey}>
                      <TableRow className={open || drawerOpen ? "bg-[var(--muted)]/40" : undefined}>
                        <TableCell>
                          <button
                            type="button"
                            aria-expanded={open}
                            aria-label={
                              open ? t("publishers.collapse") : t("publishers.expand", { name })
                            }
                            onClick={() => {
                              setOpenPublisher(open ? null : publisherKey);
                              setOpenImprint(null);
                            }}
                            title={
                              open ? t("publishers.collapse") : t("publishers.expand", { name })
                            }
                            className="mr-1.5 inline-flex size-6 items-center justify-center rounded-[var(--radius)] align-middle text-[var(--muted-foreground)] hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                          >
                            {open ? (
                              <ChevronDown aria-hidden className="size-4" />
                            ) : (
                              <ChevronRight aria-hidden className="size-4" />
                            )}
                            <span className="sr-only">
                              {open ? t("publishers.collapse") : t("publishers.expand", { name })}
                            </span>
                          </button>
                          <Hint
                            content={
                              bundle
                                ? t("shared.noPublisherHint")
                                : t("publishers.openDrawer", { name })
                            }
                          >
                            <button
                              type="button"
                              aria-expanded={drawerOpen}
                              onClick={() => setDrawerPublisher(drawerOpen ? null : publisherKey)}
                              className="text-left font-medium hover:text-[var(--primary-text)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                            >
                              {name}
                            </button>
                          </Hint>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          <span>{formatInt(row.references)}</span>
                          <span className="ml-1 text-xs text-[var(--muted-foreground)]">
                            {pct(row.share)}
                          </span>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          <span>{formatInt(row.needs_access_uncovered)}</span>
                          <span className="ml-1 text-xs text-[var(--muted-foreground)]">
                            {pct(row.needs_access_uncovered_share)}
                          </span>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatInt(row.needs_access)}
                          <span className="ml-1 text-xs text-[var(--muted-foreground)]">
                            {pct(row.needs_access_share)}
                          </span>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {pct(row.in_deal_share)}
                          {row.deal?.name && (
                            <span className="ml-1 text-xs text-[var(--muted-foreground)]">
                              {row.deal.end_year != null
                                ? t("publishers.dealUntil", {
                                    name: row.deal.name,
                                    year: row.deal.end_year,
                                  })
                                : row.deal.name}
                            </span>
                          )}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {pct(row.in_read_share)}
                        </TableCell>
                        <TableCell>
                          <OaBar split={row.oa} labels={oaLabels} className="h-2.5 w-28" />
                        </TableCell>
                        <TableCell className="text-right tabular-nums whitespace-nowrap">
                          <Hint
                            content={t("publishers.breadthTotal", {
                              count: formatInt(row.citing_works),
                            })}
                          >
                            {t("publishers.breadth", {
                              authors: row.citing_authors,
                              faculties: row.faculties,
                            })}
                          </Hint>
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {fmtOne(row.median_age)}
                        </TableCell>
                        {!provisional && (
                          <TableCell className="text-right tabular-nums">
                            {fmtGrowthPp(row.growth)}
                          </TableCell>
                        )}
                        {!provisional && (
                          <TableCell>
                            <Sparkline
                              values={row.trend.values}
                              ariaLabel={t("publishers.trendAria", { name })}
                            />
                          </TableCell>
                        )}
                      </TableRow>
                      {drawerOpen && (
                        <TableRow className="hover:bg-transparent">
                          <TableCell colSpan={colSpan} className="bg-[var(--muted)]/20">
                            <PublisherDrawer
                              inst={inst}
                              params={params}
                              publisherId={row.publisher_id ?? "none"}
                              publisherName={name}
                            />
                          </TableCell>
                        </TableRow>
                      )}
                      {open && (
                        <TableRow className="hover:bg-transparent">
                          <TableCell colSpan={colSpan} className="bg-[var(--muted)]/20">
                            <p className="text-xs font-semibold text-[var(--muted-foreground)]">
                              {t("publishers.imprints")}
                            </p>
                            {(row.imprints.length ?? 0) === 0 ? (
                              <p className="mt-1 text-sm text-[var(--muted-foreground)]">
                                {t("publishers.imprintsEmpty")}
                              </p>
                            ) : (
                              <ul className="mt-1.5 space-y-1.5">
                                {row.imprints.map((imprint) => {
                                  const imprintKey = `${publisherKey}/${imprint.id ?? imprint.name ?? ""}`;
                                  const imprintOpen = openImprint === imprintKey;
                                  return (
                                    <li key={imprintKey}>
                                      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-0.5 text-sm">
                                        <Hint
                                          content={
                                            imprintOpen
                                              ? t("publishers.imprintClose")
                                              : t("publishers.imprintOpen", {
                                                  name: displayPublisherName(imprint.name) || "",
                                                })
                                          }
                                        >
                                          <button
                                            type="button"
                                            aria-expanded={imprintOpen}
                                            onClick={() =>
                                              setOpenImprint(imprintOpen ? null : imprintKey)
                                            }
                                            className="inline-flex min-h-11 min-w-0 items-center gap-1.5 text-left font-medium hover:text-[var(--primary-text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[1024px]:min-h-0"
                                          >
                                            {imprintOpen ? (
                                              <ChevronDown
                                                aria-hidden
                                                className="size-3.5 shrink-0"
                                              />
                                            ) : (
                                              <ChevronRight
                                                aria-hidden
                                                className="size-3.5 shrink-0"
                                              />
                                            )}
                                            <span className="truncate">
                                              {displayPublisherName(imprint.name) ||
                                                imprint.id ||
                                                "—"}
                                            </span>
                                          </button>
                                        </Hint>
                                        <span className="flex items-center gap-2 text-xs tabular-nums text-[var(--muted-foreground)]">
                                          <span>{formatInt(imprint.needs_access)}</span>
                                          <OaBar
                                            split={imprint.oa}
                                            labels={oaLabels}
                                            className="h-2 w-20"
                                          />
                                          <span className="w-16 shrink-0 text-right">
                                            {formatInt(imprint.references)}
                                          </span>
                                        </span>
                                      </div>
                                      {imprintOpen && (
                                        <PublisherDrawer
                                          inst={inst}
                                          params={params}
                                          publisherId={row.publisher_id ?? "none"}
                                          publisherName={name}
                                          imprintId={imprint.id}
                                          imprintName={imprint.name}
                                        />
                                      )}
                                    </li>
                                  );
                                })}
                              </ul>
                            )}
                            {row.imprint_count > row.imprints.length && (
                              <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                                {t("publishers.imprintsCapped", {
                                  shown: row.imprints.length,
                                  total: row.imprint_count,
                                })}
                              </p>
                            )}
                          </TableCell>
                        </TableRow>
                      )}
                    </React.Fragment>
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
                  isFetching={list.isFetching}
                  label={t("publishers.pagerLabel")}
                />
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
