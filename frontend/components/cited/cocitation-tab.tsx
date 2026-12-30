"use client";

import { Search, X } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { type CitedParams, type UpdateCitedParams } from "@/components/cited/cited-params";
import { CitedError, pct, selectClass } from "@/components/cited/shared";
import { GapCsvButton } from "@/components/gap-csv-button";
import { LoadingBar } from "@/components/loading-bar";
import { ListSkeletonRows } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";
import { Hint } from "@/components/ui/hint";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useCitedCocitation, useCitedCocitationSearch } from "@/hooks/use-api";
import { useCombobox } from "@/hooks/use-combobox";
import { useInstitution } from "@/hooks/use-institution";
import { ApiError, citedCocitationCsvHref, type CitedSearchParams } from "@/lib/api";
import { formatInt } from "@/lib/format";
import { cn } from "@/lib/utils";

/** The pair-matrix sizes the CSV download offers. */
const TOP_OPTIONS = [50, 100, 200];

/** Focus picker: search cited journals by name or ISSN and store the
 * picked source id in the URL (`focus`). */
export function FocusPicker({
  filters,
  focus,
  onSelect,
}: {
  filters: CitedSearchParams;
  focus: string;
  onSelect: (sourceId: string) => void;
}) {
  const t = useTranslations("cited");
  const [query, setQuery] = React.useState("");
  const [open, setOpen] = React.useState(false);
  const trimmed = query.trim();
  const canOpen = trimmed.length >= 2;
  const search = useCitedCocitationSearch(filters, trimmed);
  const rows = React.useMemo(() => search.data?.rows ?? [], [search.data]);

  React.useEffect(() => {
    if (!canOpen) setOpen(false);
  }, [canOpen]);

  const pick = React.useCallback(
    (sourceId: string) => {
      onSelect(sourceId);
      setQuery("");
      setOpen(false);
    },
    [onSelect],
  );

  const combobox = useCombobox({
    items: rows,
    open,
    onOpenChange: setOpen,
    canOpen,
    onSelect: (row) => pick(row.source_id),
  });

  return (
    <div {...combobox.getContainerProps()} className="relative">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-72 max-w-full">
          <Search
            aria-hidden
            className="pointer-events-none absolute top-1/2 size-3.5 -translate-y-1/2 text-[var(--muted-foreground)] ltr:left-2 rtl:right-2"
          />
          <Input
            type="search"
            {...combobox.getInputProps()}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setOpen(e.target.value.trim().length >= 2);
            }}
            onFocus={() => setOpen(query.trim().length >= 2)}
            placeholder={t("tabs.cocitation.searchPlaceholder")}
            aria-label={t("tabs.cocitation.searchLabel")}
            className="h-8 pl-7 text-xs"
          />
        </div>
        {focus && (
          <button
            type="button"
            onClick={() => pick("")}
            className="inline-flex min-h-8 items-center gap-1 rounded-[var(--radius)] px-2 text-xs text-[var(--muted-foreground)] hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          >
            <X aria-hidden className="size-3.5" />
            {t("tabs.cocitation.clearFocus")}
          </button>
        )}
      </div>
      {open && (
        <div className="absolute z-20 mt-1 w-80 max-w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] shadow-md">
          {search.isPending && (
            <p
              role="status"
              aria-live="polite"
              className="px-3 py-2 text-xs text-[var(--muted-foreground)]"
            >
              {t("tabs.cocitation.searching")}
            </p>
          )}
          {search.data && rows.length === 0 && (
            <p
              role="status"
              aria-live="polite"
              className="px-3 py-2 text-xs text-[var(--muted-foreground)]"
            >
              {t("tabs.cocitation.noMatches")}
            </p>
          )}
          <div
            {...combobox.getListboxProps()}
            aria-label={t("tabs.cocitation.suggestionsLabel")}
            className={rows.length === 0 ? "hidden" : undefined}
          >
            {rows.map((row, index) => {
              const active = combobox.activeIndex === index;
              return (
                <button
                  key={row.source_id}
                  type="button"
                  {...combobox.getOptionProps(index)}
                  className={cn(
                    "flex w-full items-baseline justify-between gap-2 px-3 py-2 text-left text-xs hover:bg-[var(--muted)]/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[var(--ring)]",
                    active && "bg-[var(--muted)] ring-2 ring-inset ring-[var(--ring)]",
                  )}
                >
                  <span className="min-w-0">
                    <span className="block truncate font-medium">{row.name ?? row.source_id}</span>
                    {row.issn_l && (
                      <span className="text-[var(--muted-foreground)]">{row.issn_l}</span>
                    )}
                  </span>
                  <span className="shrink-0 text-[var(--muted-foreground)]">
                    {t("tabs.cocitation.citingWorksCount", {
                      count: formatInt(row.citing_works),
                    })}
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

/** The focus header card: what the two lists are compared against. */
function FocusHeader({
  name,
  publisher,
  citingWorks,
  references,
  unitText,
}: {
  name: string;
  publisher: string;
  citingWorks: number;
  references: number;
  unitText: string;
}) {
  const t = useTranslations("cited");
  return (
    <Card>
      <CardContent className="pt-6">
        <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
          <h3 className="text-base font-semibold">{name}</h3>
          <p className="text-xs text-[var(--muted-foreground)]">{unitText}</p>
        </div>
        {publisher && <p className="text-sm text-[var(--muted-foreground)]">{publisher}</p>}
        <p className="mt-2 text-sm">
          {t("tabs.cocitation.focusStats", {
            citingWorks: formatInt(citingWorks),
            references: formatInt(references),
          })}
        </p>
      </CardContent>
    </Card>
  );
}

/** Co-citation tab: journals related to a focus journal, either by shared
 * citers or by text similarity. */
export function CocitationTab({
  params,
  update,
}: {
  params: CitedParams;
  update: UpdateCitedParams;
}) {
  const t = useTranslations("cited");
  const inst = useInstitution();
  const focus = params.focus ?? "";
  const measure = params.measure === "references" ? "references" : "works";

  const [top, setTop] = React.useState(TOP_OPTIONS[0]);

  const data = useCitedCocitation(params.filters, focus, measure);
  const rows = React.useMemo(() => data.data?.rows ?? [], [data.data]);
  const embedding = (data.data?.embedding ?? []).filter((item) => item.issn_l);

  const sharedIssns = React.useMemo(() => {
    const coc = new Set(
      rows
        .slice(0, 10)
        .map((row) => row.issn_l)
        .filter(Boolean),
    );
    const emb = new Set(embedding.slice(0, 10).map((item) => item.issn_l));
    return new Set([...coc].filter((issn) => emb.has(issn)));
  }, [rows, embedding]);
  const overlap = data.data?.overlap ?? null;

  const setFocus = (sourceId: string) => update({ focus: sourceId || undefined });
  const setMeasure = (next: "works" | "references") =>
    update({ measure: next === "works" ? undefined : next });

  const unitText = params.filters.level
    ? `${t(`filters.level_${params.filters.level}`)}${
        params.filters.units?.length ? `: ${params.filters.units.join(", ")}` : ""
      }`
    : t("tabs.cocitation.unitAll");

  const notFound = data.isError && data.error instanceof ApiError && data.error.status === 404;

  return (
    <div>
      <section aria-labelledby="cited-cocitation-title">
        <h2 id="cited-cocitation-title" className="text-base font-semibold">
          {t("tabs.cocitation.title")}
        </h2>
        <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-2">
          <FocusPicker filters={params.filters} focus={focus} onSelect={setFocus} />
          <div
            className="flex items-center gap-1.5"
            role="group"
            aria-label={t("tabs.cocitation.measureLabel")}
          >
            {(["works", "references"] as const).map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={measure === value}
                onClick={() => setMeasure(value)}
                className={cn(
                  "rounded-full border px-3 py-1 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]",
                  measure === value
                    ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                    : "border-[var(--border)] bg-[var(--card)] text-[var(--muted-foreground)] hover:text-[var(--foreground)]",
                )}
              >
                {t(`tabs.cocitation.measure.${value}`)}
              </button>
            ))}
          </div>
        </div>

        {!focus ? (
          <div className="mt-4 max-w-2xl">
            <p className="text-sm">{t("tabs.cocitation.intro")}</p>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <label
                htmlFor="cited-cocitation-top"
                className="text-xs text-[var(--muted-foreground)]"
              >
                {t("tabs.cocitation.topLabel")}
              </label>
              <select
                id="cited-cocitation-top"
                value={top}
                onChange={(e) => setTop(Number(e.target.value))}
                className={selectClass}
              >
                {TOP_OPTIONS.map((option) => (
                  <option key={option} value={option}>
                    {formatInt(option)}
                  </option>
                ))}
              </select>
              <GapCsvButton
                href={citedCocitationCsvHref(inst, params.filters, top)}
                label={t("tabs.cocitation.pairsCsvLabel")}
              />
            </div>
          </div>
        ) : notFound ? (
          <div className="mt-4 max-w-2xl">
            <p className="text-sm">{t("tabs.cocitation.focusNotFound")}</p>
            <button
              type="button"
              onClick={() => setFocus("")}
              className="mt-2 text-sm text-[var(--primary-text)] underline-offset-2 hover:underline"
            >
              {t("tabs.cocitation.clearFocus")}
            </button>
          </div>
        ) : (
          <div className="mt-4">
            {data.isPending && <ListSkeletonRows rows={6} />}
            {data.isError && !notFound && (
              <CitedError error={data.error} retry={() => void data.refetch()} />
            )}
            {data.data && (
              <>
                <FocusHeader
                  name={data.data.focus.name ?? focus}
                  publisher={data.data.focus.publisher ?? ""}
                  citingWorks={data.data.focus.citing_works}
                  references={data.data.focus.references}
                  unitText={unitText}
                />
                <LoadingBar active={data.isFetching && !data.isPending} />
                <div className="mt-3 grid gap-4 lg:grid-cols-2">
                  <div>
                    <h3 className="text-sm font-semibold">
                      {t(
                        measure === "references"
                          ? "tabs.cocitation.cocitedByRefsTitle"
                          : "tabs.cocitation.cocitedByWorksTitle",
                      )}
                    </h3>
                    {rows.length === 0 ? (
                      <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                        {t("tabs.cocitation.empty")}
                      </p>
                    ) : (
                      <Table className="mt-2">
                        <TableHeader>
                          <TableRow>
                            <TableHead
                              className="w-8"
                              hint={t("tabs.cocitation.cocitationRankHeadHint")}
                            >
                              #
                            </TableHead>
                            <TableHead hint={t("tabs.cocitation.journalHeadHint")}>
                              {t("tabs.cocitation.journalHead")}
                            </TableHead>
                            <TableHead
                              className="text-right"
                              hint={t("tabs.cocitation.coCitingHeadHint")}
                            >
                              {t("tabs.cocitation.coCitingHead")}
                            </TableHead>
                            <TableHead
                              className="text-right"
                              hint={t("tabs.cocitation.shareHeadHint")}
                            >
                              {t("tabs.cocitation.shareHead")}
                            </TableHead>
                            <TableHead
                              className="text-right"
                              hint={t("tabs.cocitation.cosineHeadHint")}
                            >
                              {t("tabs.cocitation.cosineHead")}
                            </TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {rows.map((row, i) => {
                            const highlighted = row.issn_l != null && sharedIssns.has(row.issn_l);
                            return (
                              <TableRow
                                key={row.source_id}
                                className={highlighted ? "bg-[var(--muted)]/40" : undefined}
                              >
                                <TableCell className="tabular-nums text-[var(--muted-foreground)]">
                                  {i + 1}
                                </TableCell>
                                <TableCell className="max-w-72">
                                  <Hint
                                    content={t("tabs.cocitation.setFocusTitle", {
                                      name: row.name ?? row.source_id,
                                    })}
                                  >
                                    <button
                                      type="button"
                                      onClick={() => setFocus(row.source_id)}
                                      className="text-left font-medium underline-offset-2 hover:text-[var(--primary-text)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                                    >
                                      {row.name ?? row.source_id}
                                    </button>
                                  </Hint>
                                  <span className="block max-w-72 truncate text-xs text-[var(--muted-foreground)]">
                                    {row.publisher_name ?? ""}
                                  </span>
                                  <span className="mt-0.5 flex flex-wrap gap-1">
                                    {row.read_access && (
                                      <Hint content={t("tabs.cocitation.readBadgeTitle")}>
                                        <Badge variant="muted" className="text-[10px] font-normal">
                                          {t("tabs.cocitation.readBadge", {
                                            name: row.read_access,
                                          })}
                                        </Badge>
                                      </Hint>
                                    )}
                                    {row.in_publishing_deal && (
                                      <Badge variant="muted" className="text-[10px] font-normal">
                                        {t("tabs.cocitation.dealBadge")}
                                      </Badge>
                                    )}
                                    {highlighted && (
                                      <Badge variant="muted" className="text-[10px] font-normal">
                                        {t("tabs.cocitation.bothBadge")}
                                      </Badge>
                                    )}
                                  </span>
                                </TableCell>
                                <TableCell className="text-right tabular-nums">
                                  {formatInt(row.co_citing_works)}
                                </TableCell>
                                <TableCell className="text-right tabular-nums">
                                  {pct(row.share_of_focus)}
                                </TableCell>
                                <TableCell className="text-right tabular-nums">
                                  {row.cosine.toFixed(3)}
                                </TableCell>
                              </TableRow>
                            );
                          })}
                        </TableBody>
                      </Table>
                    )}
                  </div>
                  <div>
                    <h3 className="text-sm font-semibold">{t("tabs.cocitation.embeddingTitle")}</h3>
                    {data.data.embedding === null ? (
                      <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                        {t("tabs.cocitation.noEmbedding")}
                      </p>
                    ) : embedding.length === 0 ? (
                      <p className="mt-2 text-xs text-[var(--muted-foreground)]">
                        {t("tabs.cocitation.noEmbeddingMatches")}
                      </p>
                    ) : (
                      <Table className="mt-2">
                        <TableHeader>
                          <TableRow>
                            <TableHead className="w-8">#</TableHead>
                            <TableHead hint={t("tabs.cocitation.journalHeadHint")}>
                              {t("tabs.cocitation.journalHead")}
                            </TableHead>
                            <TableHead
                              className="text-right"
                              hint={t("tabs.cocitation.similarityHeadHint")}
                            >
                              {t("tabs.cocitation.similarityHead")}
                            </TableHead>
                            <TableHead
                              className="text-right"
                              hint={t("tabs.cocitation.cocitationRankHeadHint")}
                            >
                              {t("tabs.cocitation.cocitationRankHead")}
                            </TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {embedding.map((item, i) => {
                            const highlighted = item.issn_l != null && sharedIssns.has(item.issn_l);
                            return (
                              <TableRow
                                key={item.issn_l ?? i}
                                className={highlighted ? "bg-[var(--muted)]/40" : undefined}
                              >
                                <TableCell className="tabular-nums text-[var(--muted-foreground)]">
                                  {i + 1}
                                </TableCell>
                                <TableCell className="max-w-72">
                                  <span className="font-medium">{item.name ?? item.issn_l}</span>
                                  <span className="block max-w-72 truncate text-xs text-[var(--muted-foreground)]">
                                    {item.publisher_name ?? ""}
                                  </span>
                                </TableCell>
                                <TableCell className="text-right tabular-nums">
                                  {item.similarity != null ? pct(item.similarity) : "—"}
                                </TableCell>
                                <TableCell className="text-right tabular-nums">
                                  {item.cocitation_rank ?? "—"}
                                </TableCell>
                              </TableRow>
                            );
                          })}
                        </TableBody>
                      </Table>
                    )}
                  </div>
                </div>
                {overlap && (
                  <p className="mt-3 text-xs text-[var(--muted-foreground)]">
                    {t("tabs.cocitation.overlapNote", {
                      shared: overlap.shared,
                      k: overlap.k,
                      jaccard: pct(overlap.jaccard_at_k),
                    })}
                  </p>
                )}
                <p className="mt-2 max-w-prose text-xs text-[var(--muted-foreground)]">
                  {t("tabs.cocitation.cosineNote")} {t("tabs.cocitation.methodsNote")}
                </p>
              </>
            )}
          </div>
        )}
      </section>
    </div>
  );
}

export default CocitationTab;
