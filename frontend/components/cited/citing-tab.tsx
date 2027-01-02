"use client";

import { Download, Loader2 } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import * as React from "react";

import { Pager } from "@/components/collaborations/pager";
import { type CitedParams, type UpdateCitedParams } from "@/components/cited/cited-params";
import { hasActiveCitedFilters } from "@/components/cited/cited-params";
import { CitedEmpty, CitedError, fmtOne, pct } from "@/components/cited/shared";
import { doiHref } from "@/components/gap-entries";
import { GapCsvButton } from "@/components/gap-csv-button";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Hint } from "@/components/ui/hint";
import { Input } from "@/components/ui/input";
import { SortHead } from "@/components/ui/sort-head";
import { StatusMessage } from "@/components/ui/status-message";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  useCitedCiting,
  useCitedCitingJournals,
  useCitedCoverage,
  type CitedPage,
} from "@/hooks/use-api";
import { useInstitution } from "@/hooks/use-institution";
import {
  ApiError,
  citedCitingJournalsCsvHref,
  citedReferencesExport,
  citedReferencesQuery,
  downloadCitedFile,
  matchCitedDois,
  type CitedCitingJournalRow,
  type CitedCitingRow,
  type CitedCoverageRow,
  type CitedDoiMatchRow,
  type CitedSearchParams,
} from "@/lib/api";
import { formatInt } from "@/lib/format";
import { workTypeLabel } from "@/lib/work-type";

const PAGE_SIZE = 50;

type CitingSortKey = "year" | "references" | "title";

/** Sortable columns of the citing-journals table. */
type JournalSortKey =
  | "title"
  | "citing_works"
  | "references"
  | "references_per_work"
  | "cited_journals"
  | "read_covered_share";

type Column<K extends string = CitingSortKey> = {
  key: K;
  label: string;
  hint: string;
  numeric?: boolean;
};

/** Match statuses in display order; the API's enum values are the keys. */
const MATCH_STATUSES = [
  "ok",
  "not_in_pure",
  "no_openalex_match",
  "no_references",
  "outside_filters",
] as const;

const TEXTAREA_CLASS =
  "h-24 w-full rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 py-1.5 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]";

/** Header cell around the shared sort button: `aria-sort` and the numeric
 * alignment stay on the `th`; the first click starts numbers from the
 * largest and text from A. */
function SortTh<K extends string>({
  column,
  sort,
  dir,
  onSort,
}: {
  column: Column<K>;
  sort: K;
  dir: "asc" | "desc";
  onSort: (sort: K, dir: "asc" | "desc") => void;
}) {
  const active = sort === column.key;
  const nextDir = active ? (dir === "asc" ? "desc" : "asc") : column.numeric ? "desc" : "asc";
  return (
    <TableHead
      aria-sort={active ? (dir === "asc" ? "ascending" : "descending") : "none"}
      className={column.numeric ? "text-right" : undefined}
    >
      <SortHead
        label={column.label}
        hint={column.hint}
        direction={active ? dir : null}
        natural={column.numeric ? "desc" : "asc"}
        onClick={() => onSort(column.key, nextDir)}
      />
    </TableHead>
  );
}

/** DOIs out of the paste box: one per line, or pasted from Excel, or
 * comma-separated; doi.org links and duplicates are cleaned away. */
function parseDois(text: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of text.split(/[\s,;]+/)) {
    const doi = raw.trim().replace(/^https?:\/\/(dx\.)?doi\.org\//i, "");
    if (!doi) continue;
    const key = doi.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(doi);
  }
  return out;
}

/** One count and its share of the citable population. */
function CountCell({ count, of }: { count: number; of: number }) {
  return (
    <TableCell className="text-right tabular-nums">
      {formatInt(count)}
      {of > 0 && (
        <span className="ml-1 text-[var(--muted-foreground)]">
          {pct(of > 0 ? count / of : null)}
        </span>
      )}
    </TableCell>
  );
}

/** The journal a citing work appeared in: its title, linked to the
 * journal page when the catalogue knows the ISSN-L, with the ISSN-L
 * underneath. A source without an ISSN-L (conference proceedings, a
 * book series) shows its name alone. */
function JournalCell({
  title,
  issnL,
  fallback = "—",
}: {
  title: string | null | undefined;
  issnL: string | null | undefined;
  fallback?: string;
}) {
  const inst = useInstitution();
  const name = title ?? fallback;
  return (
    <div className="min-w-0" title={title ?? undefined}>
      {issnL ? (
        <Link
          href={`/${inst}/journals/${issnL}`}
          className="block truncate font-medium underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
        >
          {name}
        </Link>
      ) : (
        <span className={`block truncate ${title ? "" : "text-[var(--muted-foreground)]"}`}>
          {name}
        </span>
      )}
      {issnL && (
        <div className="truncate font-mono text-xs text-[var(--muted-foreground)]">{issnL}</div>
      )}
    </div>
  );
}

/** The citing journals table: every journal of the citing works in the
 * filters. The endpoint returns all rows, so sorting and paging happen
 * in the browser. */
function CitingJournalsTable({
  filters,
  hasFilters,
  onClear,
}: {
  filters: CitedSearchParams;
  hasFilters: boolean;
  onClear: () => void;
}) {
  const t = useTranslations("cited");
  const inst = useInstitution();
  const journals = useCitedCitingJournals(filters);
  const [sort, setSort] = React.useState<{ key: JournalSortKey; dir: "asc" | "desc" }>({
    key: "citing_works",
    dir: "desc",
  });
  const [offset, setOffset] = React.useState(0);
  React.useEffect(() => {
    setOffset(0);
  }, [filters, sort]);

  const columns: Column<JournalSortKey>[] = [
    {
      key: "title",
      label: t("tabs.citing.journalHead"),
      hint: t("tabs.citing.journalHeadHint"),
    },
    {
      key: "citing_works",
      label: t("tabs.citing.citingJournals.worksHead"),
      hint: t("tabs.citing.citingJournals.worksHeadHint"),
      numeric: true,
    },
    {
      key: "references",
      label: t("tabs.citing.refsHead"),
      hint: t("tabs.citing.refsHeadHint"),
      numeric: true,
    },
    {
      key: "references_per_work",
      label: t("tabs.citing.citingJournals.perWorkHead"),
      hint: t("tabs.citing.citingJournals.perWorkHeadHint"),
      numeric: true,
    },
    {
      key: "cited_journals",
      label: t("tabs.citing.citingJournals.citedHead"),
      hint: t("tabs.citing.citingJournals.citedHeadHint"),
      numeric: true,
    },
    {
      key: "read_covered_share",
      label: t("tabs.citing.readShareHead"),
      hint: t("tabs.citing.readShareHeadHint"),
      numeric: true,
    },
  ];

  const rows = React.useMemo(() => {
    const { key, dir } = sort;
    const factor = dir === "asc" ? 1 : -1;
    return [...(journals.data?.rows ?? [])].sort((a, b) => {
      if (key === "title") {
        // Named sources first, whichever way the column is sorted.
        if (!a.title || !b.title) return a.title ? -1 : b.title ? 1 : 0;
        return factor * a.title.localeCompare(b.title);
      }
      return factor * (a[key] - b[key]);
    });
  }, [journals.data, sort]);
  const page = rows.slice(offset, offset + PAGE_SIZE);
  const onSort = (key: JournalSortKey, dir: "asc" | "desc") => setSort({ key, dir });
  const num = "text-right tabular-nums";

  return (
    <Card className="relative overflow-hidden">
      <LoadingBar active={journals.isFetching && !journals.isPending} />
      <CardContent className="pt-6">
        {journals.isPending && <ListSkeletonRows rows={8} />}
        {journals.isError && <CitedError error={journals.error} retry={() => journals.refetch()} />}
        {journals.data && rows.length === 0 && (
          <CitedEmpty
            message={t("tabs.citing.citingJournals.empty")}
            hasFilters={hasFilters}
            onClear={onClear}
          />
        )}
        {journals.data && rows.length > 0 && (
          <>
            <div className="flex justify-end">
              <GapCsvButton
                href={citedCitingJournalsCsvHref(inst, filters)}
                label={t("tabs.citing.citingJournals.csvLabel")}
              />
            </div>
            <Table className="mt-3">
              <TableHeader>
                <TableRow>
                  {columns.map((column) => (
                    <SortTh
                      key={column.key}
                      column={column}
                      sort={sort.key}
                      dir={sort.dir}
                      onSort={onSort}
                    />
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {page.map((row: CitedCitingJournalRow) => (
                  <TableRow key={`${row.issn_l ?? ""}|${row.title ?? ""}`}>
                    <TableCell className="max-w-72">
                      <JournalCell
                        title={row.title}
                        issnL={row.issn_l}
                        fallback={t("tabs.citing.citingJournals.noJournal")}
                      />
                    </TableCell>
                    <TableCell className={num}>{formatInt(row.citing_works)}</TableCell>
                    <TableCell className={num}>{formatInt(row.references)}</TableCell>
                    <TableCell className={num}>{fmtOne(row.references_per_work)}</TableCell>
                    <TableCell className={num}>{formatInt(row.cited_journals)}</TableCell>
                    <TableCell className={num}>{pct(row.read_covered_share)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {rows.length > PAGE_SIZE && (
              <Pager
                offset={offset}
                shown={page.length}
                total={rows.length}
                pageSize={PAGE_SIZE}
                onOffset={setOffset}
                isFetching={journals.isFetching}
              />
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

/** Harvest coverage per citing year: how much of the citable population
 * the references harvest reached. The units filter splits the rows per
 * unit. */
function CoverageTable({ filters }: { filters: CitedSearchParams }) {
  const t = useTranslations("cited");
  const coverage = useCitedCoverage(filters);
  const rows = coverage.data?.rows ?? [];
  const showUnit = Boolean((filters.units?.length ?? 0) > 0);

  return (
    <Card className="relative overflow-hidden">
      <LoadingBar active={coverage.isFetching && !coverage.isPending} />
      <CardContent className="pt-6">
        {coverage.isPending && <ListSkeletonRows rows={4} />}
        {coverage.isError && <CitedError error={coverage.error} retry={() => coverage.refetch()} />}
        {coverage.data && rows.length === 0 && (
          <CitedEmpty
            message={t("tabs.citing.coverageEmpty")}
            hasFilters={false}
            onClear={() => {}}
          />
        )}
        {coverage.data && rows.length > 0 && (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead hint={t("tabs.citing.yearHeadHint")}>
                    {t("tabs.citing.yearHead")}
                  </TableHead>
                  {showUnit && (
                    <TableHead hint={t("tabs.citing.unitHeadHint")}>
                      {t("tabs.citing.unitHead")}
                    </TableHead>
                  )}
                  <TableHead className="text-right" hint={t("tabs.citing.pureHeadHint")}>
                    {t("tabs.citing.pureHead")}
                  </TableHead>
                  <TableHead className="text-right" hint={t("tabs.citing.doiHeadHint")}>
                    {t("tabs.citing.doiHead")}
                  </TableHead>
                  <TableHead className="text-right" hint={t("tabs.citing.matchedHeadHint")}>
                    {t("tabs.citing.matchedHead")}
                  </TableHead>
                  <TableHead className="text-right" hint={t("tabs.citing.withRefsHeadHint")}>
                    {t("tabs.citing.withRefsHead")}
                  </TableHead>
                  <TableHead className="text-right" hint={t("tabs.citing.refsHeadHint")}>
                    {t("tabs.citing.refsHead")}
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row: CitedCoverageRow) => (
                  <TableRow key={`${row.year}-${row.faculty ?? ""}`}>
                    <TableCell>{row.year}</TableCell>
                    {showUnit && <TableCell>{row.faculty ?? "—"}</TableCell>}
                    <TableCell className="text-right tabular-nums">
                      {formatInt(row.pure_works)}
                    </TableCell>
                    <CountCell count={row.with_doi} of={row.pure_works} />
                    <CountCell count={row.openalex_matched} of={row.pure_works} />
                    <CountCell count={row.with_references} of={row.pure_works} />
                    <TableCell className="text-right tabular-nums">
                      {formatInt(row.references)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            <p className="mt-2 text-xs text-[var(--muted-foreground)]">
              {t("tabs.citing.coverageNote")}
            </p>
          </>
        )}
      </CardContent>
    </Card>
  );
}

/** The paste box: check DOIs against the filters, then export the
 * matching works as a workbook. Big exports take up to a minute or two. */
function DownloadsPanel({ filters }: { filters: CitedSearchParams }) {
  const t = useTranslations("cited");
  const inst = useInstitution();
  const [doisText, setDoisText] = React.useState("");
  const [busy, setBusy] = React.useState<"check" | "excel" | "csv" | null>(null);
  const [failed, setFailed] = React.useState(false);
  const [match, setMatch] = React.useState<CitedDoiMatchRow[] | undefined>(undefined);
  /** Why the server refused the last download, kept with the selection it
   * was for: the message leaves with the filters or with the DOI list. */
  const [refused, setRefused] = React.useState<{
    selection: string;
    counts: NonNullable<ApiError["tooLarge"]>;
  } | null>(null);

  const dois = React.useMemo(() => parseDois(doisText), [doisText]);
  const query = citedReferencesQuery(filters);
  const tooLarge = refused?.selection === `${query}&${doisText}` ? refused.counts : null;

  const check = async () => {
    setBusy("check");
    setFailed(false);
    try {
      const data = await matchCitedDois(inst, filters, dois);
      setMatch(data.rows);
    } catch {
      setFailed(true);
    } finally {
      setBusy(null);
    }
  };

  const download = async (kind: "excel" | "csv") => {
    setBusy(kind);
    setFailed(false);
    setRefused(null);
    try {
      const request = citedReferencesExport(inst, kind, query, dois);
      await downloadCitedFile(request.path, request.query, request.body);
    } catch (err) {
      if (err instanceof ApiError && err.tooLarge) {
        setRefused({ selection: `${query}&${doisText}`, counts: err.tooLarge });
      } else {
        setFailed(true);
      }
    } finally {
      setBusy(null);
    }
  };

  const counts = React.useMemo(() => {
    const out = new Map<string, number>();
    for (const row of match ?? []) {
      out.set(row.status, (out.get(row.status) ?? 0) + 1);
    }
    return out;
  }, [match]);
  const notOk = (match ?? []).filter((row) => row.status !== "ok");

  return (
    <div>
      <h3 className="text-sm font-semibold">{t("tabs.citing.download.title")}</h3>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          onClick={() => void download("excel")}
          disabled={busy !== null}
        >
          {busy === "excel" ? (
            <Loader2 aria-hidden className="size-3.5 animate-spin" />
          ) : (
            <Download aria-hidden className="size-3.5 shrink-0" />
          )}
          {dois.length > 0
            ? t("tabs.citing.download.excelDoisLabel", { count: dois.length })
            : t("tabs.citing.download.excelLabel")}
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void download("csv")}
          disabled={busy !== null}
        >
          {busy === "csv" ? (
            <Loader2 aria-hidden className="size-3.5 animate-spin" />
          ) : (
            <Download aria-hidden className="size-3.5 shrink-0" />
          )}
          {t("tabs.citing.download.csvLabel")}
        </Button>
      </div>
      {tooLarge && (
        <p role="alert" className="mt-3 max-w-prose text-xs text-[var(--destructive)]">
          {t("tabs.citing.download.tooLarge", {
            count: formatInt(tooLarge.count),
            limit: formatInt(tooLarge.limit),
          })}
        </p>
      )}
      <div className="mt-3 max-w-xl">
        <label htmlFor="cited-citing-dois" className="text-xs font-medium">
          {t("tabs.citing.download.doisLabel")}
        </label>
        <textarea
          id="cited-citing-dois"
          value={doisText}
          onChange={(e) => setDoisText(e.target.value)}
          placeholder={t("tabs.citing.download.doisPlaceholder")}
          className={`${TEXTAREA_CLASS} mt-1`}
        />
        <div className="mt-2 flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => void check()}
            disabled={busy !== null || dois.length === 0}
          >
            {busy === "check" && <Loader2 aria-hidden className="size-3.5 animate-spin" />}
            {t("tabs.citing.download.checkLabel", { count: dois.length })}
          </Button>
          {failed && (
            <p role="alert" className="text-xs text-[var(--destructive)]">
              {t("tabs.citing.download.downloadError")}
            </p>
          )}
        </div>
      </div>
      {match && (
        <div className="mt-3 max-w-xl">
          <p className="text-xs text-[var(--muted-foreground)]">
            {MATCH_STATUSES.map((status) => (
              <span key={status} className="mr-3 inline-flex items-baseline gap-1">
                <Hint content={t(`tabs.citing.matchStatusHint.${status}`)}>
                  {t(`tabs.citing.matchStatus.${status}`)}
                </Hint>
                <span className="tabular-nums">: {formatInt(counts.get(status) ?? 0)}</span>
              </span>
            ))}
          </p>
          {notOk.length > 0 && (
            <Table className="mt-2">
              <TableHeader>
                <TableRow>
                  <TableHead>{t("tabs.citing.download.matchDoiHead")}</TableHead>
                  <TableHead hint={t("tabs.citing.download.matchStatusHint")}>
                    {t("tabs.citing.download.matchStatusHead")}
                  </TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {notOk.map((row) => (
                  <TableRow key={row.doi}>
                    <TableCell className="font-mono text-xs">{row.doi}</TableCell>
                    <TableCell className="text-xs">
                      {t(`tabs.citing.matchStatus.${row.status}`)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </div>
      )}
      <p className="mt-3 max-w-prose text-xs text-[var(--muted-foreground)]">
        {t("tabs.citing.download.sheetsNote")}
      </p>
    </div>
  );
}

/** Citing works tab: the UT publications behind the filtered references,
 * their harvest coverage and journals, and the reference exports. */
export function CitingTab({ params, update }: { params: CitedParams; update: UpdateCitedParams }) {
  const t = useTranslations("cited");
  const tc = useTranslations("common");

  const sort = ((params.sort as CitingSortKey) ?? "year") as CitingSortKey;
  const dir = params.dir ?? "desc";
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
  const citing = useCitedCiting(params.filters, page, params.q);

  const rows = citing.data?.rows ?? [];
  const total = citing.data?.total ?? 0;

  const onSort = (nextSort: CitingSortKey, nextDir: "asc" | "desc") =>
    update({
      sort: nextSort === "year" ? undefined : nextSort,
      dir: nextDir === "desc" ? undefined : nextDir,
    });

  const columns: Column[] = [
    {
      key: "year",
      label: t("tabs.citing.yearHead"),
      hint: t("tabs.citing.yearHeadHint"),
      numeric: true,
    },
    {
      key: "references",
      label: t("tabs.citing.refsHead"),
      hint: t("tabs.citing.refsHeadHint"),
      numeric: true,
    },
    { key: "title", label: t("tabs.citing.titleHead"), hint: t("tabs.citing.titleHeadHint") },
  ];

  const num = "text-right tabular-nums";

  return (
    <div>
      <section aria-labelledby="cited-citing-title">
        <h2 id="cited-citing-title" className="text-base font-semibold">
          {t("tabs.citing.title")}
        </h2>
        <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
          {t("tabs.citing.intro")}
        </p>

        <div className="mt-3">
          <h3 className="text-sm font-semibold">{t("tabs.citing.coverageTitle")}</h3>
          <div className="mt-2">
            <CoverageTable filters={params.filters} />
          </div>
        </div>

        <div className="mt-4">
          <h3 className="text-sm font-semibold">{t("tabs.citing.citingJournals.title")}</h3>
          <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
            {t("tabs.citing.citingJournals.intro")}
          </p>
          <div className="mt-3">
            <CitingJournalsTable
              filters={params.filters}
              hasFilters={hasActiveCitedFilters(params)}
              onClear={() => update({ filters: {} })}
            />
          </div>
        </div>

        <Card className="mt-4">
          <CardContent className="pt-6">
            <DownloadsPanel filters={params.filters} />
          </CardContent>
        </Card>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-xs">
          <Input
            type="search"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder={t("tabs.citing.searchPlaceholder")}
            aria-label={t("tabs.citing.searchPlaceholder")}
            className="h-8 w-64 text-xs"
          />
          <StatusMessage variant="status" className="text-[var(--muted-foreground)]">
            {t("tabs.citing.worksCount", { total: formatInt(total) })}
          </StatusMessage>
        </div>

        <Card className="relative mt-3 overflow-hidden">
          <LoadingBar active={citing.isFetching && !citing.isPending} />
          <CardContent className="pt-6">
            {citing.isPending && <ListSkeletonRows rows={8} />}
            {citing.isError && <CitedError error={citing.error} retry={() => citing.refetch()} />}
            {citing.data && rows.length === 0 && (
              <CitedEmpty
                message={t("tabs.citing.empty")}
                hasFilters={hasActiveCitedFilters(params)}
                onClear={() => update({ filters: {} })}
              />
            )}
            {citing.data && rows.length > 0 && (
              <>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <SortTh column={columns[0]} sort={sort} dir={dir} onSort={onSort} />
                      <SortTh column={columns[2]} sort={sort} dir={dir} onSort={onSort} />
                      <TableHead hint={t("tabs.citing.typeHeadHint")}>
                        {t("tabs.citing.typeHead")}
                      </TableHead>
                      <TableHead hint={t("tabs.citing.journalHeadHint")}>
                        {t("tabs.citing.journalHead")}
                      </TableHead>
                      <TableHead hint={t("tabs.citing.facultiesHeadHint")}>
                        {t("tabs.citing.facultiesHead")}
                      </TableHead>
                      <SortTh column={columns[1]} sort={sort} dir={dir} onSort={onSort} />
                      <TableHead className="text-right" hint={t("tabs.citing.journalsHeadHint")}>
                        {t("tabs.citing.journalsHead")}
                      </TableHead>
                      <TableHead className="text-right" hint={t("tabs.citing.readShareHeadHint")}>
                        {t("tabs.citing.readShareHead")}
                      </TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {rows.map((row: CitedCitingRow) => {
                      const href = doiHref(row.doi ?? null);
                      return (
                        <TableRow key={row.pure_uuid}>
                          <TableCell className={num}>{row.year}</TableCell>
                          <TableCell className="max-w-80">
                            {href ? (
                              <a
                                href={href}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="font-medium underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
                              >
                                {row.title ?? row.doi ?? row.pure_uuid}
                              </a>
                            ) : (
                              (row.title ?? row.pure_uuid)
                            )}
                          </TableCell>
                          <TableCell className="max-w-40 truncate">
                            {workTypeLabel(tc, row.type) ?? "—"}
                          </TableCell>
                          <TableCell className="max-w-72">
                            <JournalCell title={row.journal_title} issnL={row.issn_l} />
                          </TableCell>
                          <TableCell className="max-w-52 truncate text-[var(--muted-foreground)]">
                            {row.faculties ?? "—"}
                          </TableCell>
                          <TableCell className={num}>{formatInt(row.references)}</TableCell>
                          <TableCell className={num}>{formatInt(row.journals)}</TableCell>
                          <TableCell className={num}>
                            {row.read_covered_share != null ? pct(row.read_covered_share) : "—"}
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
                    isFetching={citing.isFetching}
                  />
                )}
              </>
            )}
          </CardContent>
        </Card>
      </section>
    </div>
  );
}

export default CitingTab;
