"use client";

import { ArrowDown, ArrowUp } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { Pager } from "@/components/collaborations/pager";
import type { CitedParams, UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import {
  CITED_OA_GROUPS,
  CitedEmpty,
  CitedError,
  citedOaColor,
  type CitedOaGroup,
  publisherRowLabel,
  useCitedOaLabels,
} from "@/components/cited/shared";
import { doiHref } from "@/components/gap-entries";
import { GapCsvButton } from "@/components/gap-csv-button";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useCitedWorks, type CitedPage } from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import { useSiteMeta } from "@/hooks/use-site-meta";
import { citedCsvHref, type CitedWorkRow } from "@/lib/api";
import { formatInt } from "@/lib/format";
import { workTypeLabel } from "@/lib/work-type";

const PAGE_SIZE = 50;

type WorksSortKey = "citing_works" | "year" | "cited_by";

type Column = { key: WorksSortKey; label: string; numeric?: boolean };

function SortButton({
  column,
  sort,
  dir,
  onSort,
}: {
  column: Column;
  sort: WorksSortKey;
  dir: "asc" | "desc";
  onSort: (sort: WorksSortKey, dir: "asc" | "desc") => void;
}) {
  const t = useTranslations("cited");
  const active = sort === column.key;
  const nextDir = active ? (dir === "asc" ? "desc" : "asc") : "desc";
  const Icon = active ? (dir === "asc" ? ArrowUp : ArrowDown) : null;
  return (
    <button
      type="button"
      onClick={() => onSort(column.key, nextDir)}
      title={t("tabs.works.sortTitle", { column: column.label })}
      className="inline-flex min-h-11 min-w-11 items-center gap-1 rounded-[var(--radius)] text-left hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[1024px]:min-h-0 min-[1024px]:min-w-0"
    >
      {column.label}
      {Icon && <Icon aria-hidden className="size-3.5" />}
    </button>
  );
}

function SortHead({
  column,
  sort,
  dir,
  onSort,
}: {
  column: Column;
  sort: WorksSortKey;
  dir: "asc" | "desc";
  onSort: (sort: WorksSortKey, dir: "asc" | "desc") => void;
}) {
  const active = sort === column.key;
  return (
    <TableHead
      aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : "none"}
      className={column.numeric ? "text-right" : undefined}
    >
      <SortButton column={column} sort={sort} dir={dir} onSort={onSort} />
    </TableHead>
  );
}

/** Free copy first, then the DOI landing page. */
function workHref(row: CitedWorkRow): string | null {
  if (row.oa_url) return row.oa_url;
  return doiHref(row.doi ?? null);
}

/** The OA status of one cited work: a coloured dot and its name, linked
 * to the open copy when one exists. */
function OaStatus({ row, labels }: { row: CitedWorkRow; labels: Record<string, string> }) {
  if (!row.oa_status && !row.oa_url) {
    return <span className="text-[var(--muted-foreground)]">—</span>;
  }
  const status = row.oa_status;
  const isKnownGroup = status != null && (CITED_OA_GROUPS as readonly string[]).includes(status);
  const label = (status && isKnownGroup && labels[status]) || status || "";
  const dotColor =
    isKnownGroup && status ? citedOaColor(status as CitedOaGroup) : "var(--oa-unknown)";
  const body = (
    <>
      <span
        aria-hidden
        className="inline-block size-2.5 shrink-0 rounded-full"
        style={{ backgroundColor: dotColor }}
        data-oa={status ?? undefined}
      />
      {label}
    </>
  );
  return row.oa_url ? (
    <a
      href={row.oa_url}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex items-center gap-1.5 underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
      title={row.oa_url}
    >
      {body}
    </a>
  ) : (
    <span className="inline-flex items-center gap-1.5">{body}</span>
  );
}

/** Works tab: the most-cited works of the filter set, with how often and
 * by whom UT cites them. Sort lives in the URL (`sort`). */
export function WorksTab({ params, update }: { params: CitedParams; update: UpdateCitedParams }) {
  const t = useTranslations("cited");
  const tc = useTranslations("common");
  const inst = useInstitution();
  const site = useSiteMeta();
  const oaLabels = useCitedOaLabels();

  const sort = ((params.sort as WorksSortKey) ?? "citing_works") as WorksSortKey;
  const dir = params.dir ?? "desc";
  const fetched = params.fetched !== false;
  const [searchInput, setSearchInput] = React.useState(params.q ?? "");
  React.useEffect(() => {
    setSearchInput(params.q ?? "");
  }, [params.q]);
  React.useEffect(() => {
    const trimmed = searchInput.trim() || undefined;
    if (trimmed === (params.q ?? undefined)) return;
    const id = window.setTimeout(() => {
      update({ q: trimmed });
    }, 300);
    return () => window.clearTimeout(id);
  }, [searchInput, params.q, update]);

  const [offset, setOffset] = React.useState(0);
  React.useEffect(() => {
    setOffset(0);
  }, [params]);

  const page: CitedPage = { sort, dir, offset, limit: PAGE_SIZE };
  const works = useCitedWorks(params.filters, "references", page, fetched, params.q);

  const rows = works.data?.rows ?? [];
  const total = works.data?.total ?? 0;

  const onSort = (nextSort: WorksSortKey, nextDir: "asc" | "desc") =>
    update({
      sort: nextSort === "citing_works" ? undefined : nextSort,
      dir: nextDir === "desc" ? undefined : nextDir,
    });

  const columns: Column[] = [
    { key: "citing_works", label: t("tabs.works.citingWorksHead"), numeric: true },
    { key: "year", label: t("tabs.works.yearHead"), numeric: true },
    { key: "cited_by", label: t("tabs.works.citedByHead"), numeric: true },
  ];

  const worksExtra = [
    fetched ? "fetched=true" : "fetched=false",
    params.q ? `q=${encodeURIComponent(params.q)}` : "",
  ]
    .filter(Boolean)
    .join("&");
  const worksCsvHref = citedCsvHref(inst, "works.csv", params.filters, "references", worksExtra);
  const num = "text-right tabular-nums";

  return (
    <div>
      <section aria-labelledby="cited-works-title">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="cited-works-title" className="text-base font-semibold">
            {t("tabs.works.title")}
          </h2>
        </div>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-xs">
          <div className="flex flex-wrap items-center gap-3">
            <Input
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder={t("tabs.works.searchPlaceholder")}
              aria-label={t("tabs.works.searchPlaceholder")}
              className="h-8 w-64 text-xs"
            />
            <label
              htmlFor="cited-works-fetched"
              className="flex min-w-0 cursor-pointer items-center gap-1.5 text-[var(--muted-foreground)]"
              title={t("tabs.works.fetchedHint")}
            >
              <input
                id="cited-works-fetched"
                type="checkbox"
                checked={fetched}
                onChange={(e) => update({ fetched: e.target.checked ? undefined : false })}
                className="size-3.5 accent-[var(--primary)]"
              />
              {t("tabs.works.fetchedLabel")}
            </label>
          </div>
          <GapCsvButton href={worksCsvHref} />
        </div>
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("tabs.works.csvNote")}</p>

        <Card className="relative mt-3 overflow-hidden">
          <LoadingBar active={works.isFetching && !works.isPending} />
          <CardContent className="pt-6">
            {works.isPending && <ListSkeletonRows rows={8} />}
            {works.isError && <CitedError error={works.error} retry={() => works.refetch()} />}
            {works.data && rows.length === 0 && (
              <CitedEmpty
                message={t("tabs.works.empty")}
                hasFilters={hasActiveCitedFilters(params)}
                onClear={() => update({ filters: {} })}
              />
            )}
            {works.data && rows.length > 0 && (
              <>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>{t("tabs.works.titleHead")}</TableHead>
                      <SortHead column={columns[1]} sort={sort} dir={dir} onSort={onSort} />
                      <TableHead>{t("tabs.works.typeHead")}</TableHead>
                      <TableHead>{t("tabs.works.sourceHead")}</TableHead>
                      <TableHead>{t("tabs.works.publisherHead")}</TableHead>
                      <TableHead>{t("tabs.works.oaHead")}</TableHead>
                      <TableHead>{t("tabs.works.inDealHead")}</TableHead>
                      <TableHead>{t("tabs.works.readHead")}</TableHead>
                      <TableHead>{t("tabs.works.licenseHead")}</TableHead>
                      <SortHead column={columns[0]} sort={sort} dir={dir} onSort={onSort} />
                      <TableHead className="text-right">{t("tabs.works.authorsHead")}</TableHead>
                      <SortHead column={columns[2]} sort={sort} dir={dir} onSort={onSort} />
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows.map((row) => {
                      const href = workHref(row);
                      return (
                        <TableRow key={row.w_id}>
                          <TableCell className="max-w-80">
                            {href ? (
                              <a
                                href={href}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="font-medium underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
                              >
                                {row.title ?? row.w_id}
                              </a>
                            ) : (
                              (row.title ?? row.w_id)
                            )}
                            {row.is_own && (
                              <Badge variant="muted" className="ml-2 text-[10px] font-normal">
                                {t("tabs.works.ownBadge", { inst: site.short || site.name })}
                              </Badge>
                            )}
                          </TableCell>
                          <TableCell className={num}>{row.publication_year ?? "—"}</TableCell>
                          <TableCell className="max-w-40 truncate">
                            {workTypeLabel(tc, row.work_type) ?? "—"}
                          </TableCell>
                          <TableCell className="max-w-52 truncate">
                            {row.source_name ?? "—"}
                          </TableCell>
                          <TableCell className="max-w-52 truncate text-[var(--muted-foreground)]">
                            {publisherRowLabel(row.publisher_id, row.publisher_name, t)}
                          </TableCell>
                          <TableCell>
                            <OaStatus row={row} labels={oaLabels} />
                          </TableCell>
                          <TableCell>
                            {row.in_deal ? (
                              <Badge variant="muted" className="text-[10px] font-normal">
                                {t("tabs.works.inDealBadge")}
                              </Badge>
                            ) : (
                              <span className="text-[var(--muted-foreground)]">—</span>
                            )}
                          </TableCell>
                          <TableCell className="max-w-52 truncate">
                            {row.in_read ? (
                              <span title={row.read_deal_name ?? undefined}>
                                <Badge variant="muted" className="text-[10px] font-normal">
                                  {t("tabs.works.readBadge")}
                                </Badge>
                                {row.read_deal_name && (
                                  <span className="ml-1 text-[var(--muted-foreground)]">
                                    {row.read_deal_name}
                                  </span>
                                )}
                              </span>
                            ) : (
                              <span className="text-[var(--muted-foreground)]">—</span>
                            )}
                          </TableCell>
                          <TableCell className="text-[var(--muted-foreground)]">
                            {row.best_oa_license ?? row.primary_license ?? "—"}
                          </TableCell>
                          <TableCell className={num}>{formatInt(row.citing_works)}</TableCell>
                          <TableCell className={num}>{formatInt(row.citing_authors)}</TableCell>
                          <TableCell className={num}>
                            {row.cited_by_count != null ? formatInt(row.cited_by_count) : "—"}
                          </TableCell>
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
                {total > PAGE_SIZE && (
                  <Pager
                    offset={offset}
                    shown={rows.length}
                    total={total}
                    pageSize={PAGE_SIZE}
                    onOffset={setOffset}
                    isFetching={works.isFetching}
                  />
                )}
                <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                  {t("tabs.works.authorsNote", { inst: site.short || site.name })}
                </p>
              </>
            )}
          </CardContent>
        </Card>
      </section>
    </div>
  );
}

export default WorksTab;
