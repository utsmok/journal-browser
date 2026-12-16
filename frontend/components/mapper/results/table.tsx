"use client";

/**
 * The table view: every field and signal as a column (Lens style).
 * TanStack Table owns the column model, visibility and order; this
 * component owns the markup, header sorting (context sort for the
 * signal keys, local sort for the text columns) and the Columns menu,
 * persisted in localStorage.
 */
import { ChevronLeft, ChevronRight, Table2 as ColumnsIcon } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";
import {
  columnOrderingFeature,
  columnVisibilityFeature,
  tableFeatures,
  useTable,
  type ColumnDef,
} from "@tanstack/react-table";

import { Menu, MenuCheck } from "@/components/mapper/results/menu";
import { ShowMoreButton, usePageLimit } from "@/components/mapper/results/pager";
import { Badge } from "@/components/ui/badge";
import { Hint } from "@/components/ui/hint";
import { buttonVariants } from "@/components/ui/button";
import { SortHead } from "@/components/ui/sort-head";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatInt } from "@/lib/format";
import { SORT_KEYS, useResultsView, type ResultRow, type SortKey } from "@/lib/mapper/results";
import { cn } from "@/lib/utils";

const features = tableFeatures({ columnVisibilityFeature, columnOrderingFeature });

/** Column order as the table renders it; ids double as message keys under "table". */
const COLUMN_ORDER = [
  "check",
  "rank",
  "score",
  "title",
  "authors",
  "year",
  "venue",
  "type",
  "cited_by_count",
  "keyword_rank",
  "semantic_rank",
  "cites_seeds",
  "cited_by_seeds",
  "cocitation",
  "coupling",
  "similarity",
  "cited_in_list",
  "excluded_share",
  "methods",
  "cluster",
  "topic",
  "state",
] as const;

type ColumnId = (typeof COLUMN_ORDER)[number];

const STORAGE_KEY = "jb-mapper-results-table";

const collator = new Intl.Collator("en", { numeric: true, sensitivity: "base" });

/** Columns the workspace context sorts (the score and the signals). */
function isContextSort(id: string): id is SortKey {
  return (SORT_KEYS as readonly string[]).includes(id);
}

function sortValueFor(
  id: string,
  row: ResultRow,
  clusterLabels: Map<number, string>,
): string | number {
  switch (id) {
    case "rank":
      return row.rank;
    case "score":
      return row.score;
    case "title":
      return row.title;
    case "authors":
      return row.authors.join(", ");
    case "year":
      return row.year ?? Number.NEGATIVE_INFINITY;
    case "venue":
      return row.venue ?? "";
    case "type":
      return row.type ?? "";
    case "cited_by_count":
      return row.cited_by_count;
    case "cites_seeds":
      return row.signals.cites_seeds;
    case "cited_by_seeds":
      return row.signals.cited_by_seeds;
    case "keyword_rank":
      return row.signals.keyword_rank ?? Number.POSITIVE_INFINITY;
    case "semantic_rank":
      return row.signals.semantic_rank ?? Number.POSITIVE_INFINITY;
    case "cocitation":
      return row.signals.cocitation;
    case "coupling":
      return row.signals.coupling;
    case "similarity":
      return row.signals.similarity ?? -1;
    case "cited_in_list":
      return row.signals.cited_in_list;
    case "excluded_share":
      return row.signals.excluded_share;
    case "methods":
      return row.methods.length;
    case "cluster":
      return row.cluster === null ? "" : (clusterLabels.get(row.cluster) ?? `#${row.cluster}`);
    case "topic":
      return row.topic ?? "";
    case "state":
      return row.state;
    default:
      return "";
  }
}

function formatSignal(id: ColumnId, row: ResultRow): React.ReactNode {
  const s = row.signals;
  const missing = <span className="text-[var(--muted-foreground)]">—</span>;
  switch (id) {
    case "keyword_rank":
      return s.keyword_rank === null ? missing : formatInt(s.keyword_rank);
    case "semantic_rank":
      return s.semantic_rank === null ? missing : formatInt(s.semantic_rank);
    case "cites_seeds":
      return formatInt(s.cites_seeds);
    case "cited_by_seeds":
      return formatInt(s.cited_by_seeds);
    case "cocitation":
      return s.cocitation.toFixed(2);
    case "coupling":
      return s.coupling.toFixed(2);
    case "similarity":
      return s.similarity === null ? missing : `${Math.round(s.similarity * 100)}%`;
    case "cited_in_list":
      return formatInt(s.cited_in_list);
    case "excluded_share":
      return `${Math.round(s.excluded_share * 100)}%`;
    default:
      return null;
  }
}

const STATE_LABEL: Record<ResultRow["state"], string> = {
  core: "state.core",
  included: "state.included",
  candidate: "state.candidate",
  excluded: "state.excluded",
};

export default function TableRows() {
  const t = useTranslations("mapperResults");
  const { data, visible, checked, toggleChecked, sort, descending, setSort, focused, focus } =
    useResultsView();

  const [order, setOrder] = React.useState<string[]>([...COLUMN_ORDER]);
  const [hidden, setHidden] = React.useState<ReadonlySet<string>>(new Set());
  const [localSort, setLocalSort] = React.useState<{ id: string; desc: boolean } | null>(null);

  React.useEffect(() => {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      const stored = JSON.parse(raw) as { order?: string[]; hidden?: string[] };
      if (Array.isArray(stored.order)) {
        const known = stored.order.filter((id) => (COLUMN_ORDER as readonly string[]).includes(id));
        setOrder([...known, ...COLUMN_ORDER.filter((id) => !known.includes(id))]);
      }
      if (Array.isArray(stored.hidden)) setHidden(new Set(stored.hidden));
    } catch {
      // A broken stored layout falls back to the default columns.
    }
  }, []);

  React.useEffect(() => {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ order, hidden: [...hidden] }));
    } catch {
      // Without storage the choice only lasts this visit.
    }
  }, [order, hidden]);

  const clusterLabels = React.useMemo(() => {
    const map = new Map<number, string>();
    for (const c of data?.clusters ?? []) map.set(c.id, c.label);
    return map;
  }, [data]);

  const rows = React.useMemo(() => {
    if (!localSort) return visible;
    const sign = localSort.desc ? -1 : 1;
    return [...visible].sort(
      (a, b) =>
        sign *
        (compareValues(
          sortValueFor(localSort.id, a, clusterLabels),
          sortValueFor(localSort.id, b, clusterLabels),
        ) || a.rank - b.rank),
    );
  }, [visible, localSort, clusterLabels]);

  const columns = React.useMemo<ColumnDef<typeof features, ResultRow>[]>(
    () => COLUMN_ORDER.map((id) => ({ id: id as string })),
    [],
  );

  const columnVisibility = React.useMemo<Record<string, boolean>>(
    () => Object.fromEntries([...hidden].map((id) => [id, false])),
    [hidden],
  );

  const { limit, hasMore, more } = usePageLimit(visible.length);
  const paged = React.useMemo(() => rows.slice(0, limit), [rows, limit]);

  const table = useTable({
    features,
    columns,
    data: paged,
    state: { columnVisibility, columnOrder: order },
  });

  const onHeaderClick = (id: string) => {
    if (isContextSort(id)) {
      setSort(id, sort === id ? !descending : true);
      setLocalSort(null);
      return;
    }
    setLocalSort((prev) =>
      prev && prev.id === id ? { id, desc: !prev.desc } : { id, desc: false },
    );
  };

  const activeDirection = (id: string): "asc" | "desc" | null => {
    if (localSort && localSort.id === id) return localSort.desc ? "desc" : "asc";
    if (!localSort && sort === id) return descending ? "desc" : "asc";
    return null;
  };

  const moveColumn = (index: number, delta: -1 | 1) => {
    setOrder((prev) => {
      const next = [...prev];
      const target = index + delta;
      if (target < 0 || target >= next.length) return prev;
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
  };

  const toggleHidden = (id: string) =>
    setHidden((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const columnLabel = (id: string) => t(`table.${id}`);
  const columnHint = (id: string) => {
    const keys: Record<string, true> = {
      rank: true,
      score: true,
      seed_links: true,
      similarity: true,
      keyword_rank: true,
      semantic_rank: true,
      cocitation: true,
      coupling: true,
      cited_in_list: true,
      excluded_share: true,
    };
    return keys[id] ? t(`hints.${id}`) : undefined;
  };

  const renderCell = (id: string, row: ResultRow): React.ReactNode => {
    switch (id) {
      case "check":
        return (
          <input
            type="checkbox"
            checked={checked.has(row.work_id)}
            onChange={() => toggleChecked(row.work_id)}
            aria-label={t("list.select")}
            onClick={(e) => e.stopPropagation()}
            className="size-4"
          />
        );
      case "rank":
        return <span className="tabular-nums">{row.rank}</span>;
      case "score":
        return (
          <span className="flex items-center gap-1.5" title={t("hints.score")}>
            <span aria-hidden className="h-1.5 w-12 overflow-hidden rounded-full bg-[var(--muted)]">
              <span
                className="block h-full rounded-full bg-[var(--primary)]"
                style={{ width: `${Math.max(2, Math.round(row.score))}%` }}
              />
            </span>
            <span className="tabular-nums">{Math.round(row.score)}</span>
          </span>
        );
      case "title":
        return (
          <Hint content={row.title} className="max-w-sm">
            <button
              type="button"
              onClick={() => focus(row.work_id)}
              className="max-w-[24rem] truncate text-left font-medium underline-offset-2 hover:text-[var(--primary-text)] hover:underline"
            >
              {row.title}
            </button>
          </Hint>
        );
      case "authors":
        return (
          <span className="line-clamp-2 max-w-[14rem] text-[var(--muted-foreground)]">
            {row.authors.join(", ")}
          </span>
        );
      case "year":
        return <span className="tabular-nums">{row.year ?? "—"}</span>;
      case "venue":
        return <span className="max-w-[14rem] truncate">{row.venue ?? "—"}</span>;
      case "type":
        return <span>{row.type ?? "—"}</span>;
      case "cited_by_count":
        return <span className="tabular-nums">{formatInt(row.cited_by_count)}</span>;
      case "methods":
        return (
          <span className="flex max-w-[10rem] flex-wrap gap-1">
            {row.methods.map((m) => (
              <Badge key={m} variant="outline">
                {t(`methods_short.${m}`)}
              </Badge>
            ))}
          </span>
        );
      case "cluster":
        return (
          <span>
            {row.cluster === null ? "—" : (clusterLabels.get(row.cluster) ?? `#${row.cluster}`)}
          </span>
        );
      case "topic":
        return <span className="max-w-[12rem] truncate">{row.topic ?? "—"}</span>;
      case "state":
        return <Badge variant="muted">{t(STATE_LABEL[row.state])}</Badge>;
      default:
        return <span className="tabular-nums">{formatSignal(id as ColumnId, row)}</span>;
    }
  };

  const headerGroups = table.getHeaderGroups();
  const bodyRows = table.getRowModel().rows;

  return (
    <div>
      <div className="mb-2 flex justify-end">
        <Menu
          label={t("table.columns")}
          panelClassName="w-72"
          triggerClassName={cn(buttonVariants({ variant: "outline", size: "sm" }), "gap-1.5")}
          panel={() => (
            <>
              <p className="mb-1 text-xs font-semibold text-[var(--muted-foreground)]">
                {t("table.columnsPanel")}
              </p>
              {order.map((id, index) => (
                <div key={id} className="flex items-center justify-between gap-2">
                  <MenuCheck checked={!hidden.has(id)} onChange={() => toggleHidden(id)}>
                    {columnLabel(id)}
                  </MenuCheck>
                  <span className="flex shrink-0">
                    <button
                      type="button"
                      aria-label={t("table.moveLeft", { column: columnLabel(id) })}
                      disabled={index === 0}
                      onClick={() => moveColumn(index, -1)}
                      className="rounded-[var(--radius)] p-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-40"
                    >
                      <ChevronLeft aria-hidden className="size-3.5" />
                    </button>
                    <button
                      type="button"
                      aria-label={t("table.moveRight", { column: columnLabel(id) })}
                      disabled={index === order.length - 1}
                      onClick={() => moveColumn(index, 1)}
                      className="rounded-[var(--radius)] p-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)] disabled:opacity-40"
                    >
                      <ChevronRight aria-hidden className="size-3.5" />
                    </button>
                  </span>
                </div>
              ))}
            </>
          )}
        >
          <ColumnsIcon aria-hidden className="size-3.5" />
          {t("table.columns")}
        </Menu>
      </div>
      {bodyRows.length === 0 ? (
        <p className="py-6 text-center text-sm text-[var(--muted-foreground)]">{t("empty")}</p>
      ) : (
        <Table>
          <TableHeader>
            {headerGroups.map((group) => (
              <tr key={group.id}>
                {group.headers.map((header) => {
                  const id = header.column.id;
                  const direction = activeDirection(id);
                  return (
                    <TableHead
                      key={id}
                      aria-sort={
                        direction === "asc"
                          ? "ascending"
                          : direction === "desc"
                            ? "descending"
                            : undefined
                      }
                      className="whitespace-nowrap"
                    >
                      {sortable(id) ? (
                        <SortHead
                          label={columnLabel(id)}
                          hint={columnHint(id)}
                          direction={direction}
                          natural={numericColumns.has(id as ColumnId) ? "desc" : "asc"}
                          onClick={() => onHeaderClick(id)}
                        />
                      ) : (
                        columnLabel(id)
                      )}
                    </TableHead>
                  );
                })}
              </tr>
            ))}
          </TableHeader>
          <TableBody>
            {bodyRows.map((row) => (
              <TableRow
                key={row.original.work_id}
                onClick={() => focus(row.original.work_id)}
                className={cn(
                  "cursor-pointer",
                  focused === row.original.work_id && "bg-[var(--brand-tint-bg)]",
                )}
              >
                {row.getVisibleCells().map((cell) => (
                  <TableCell key={cell.id}>{renderCell(cell.column.id, row.original)}</TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {hasMore && <ShowMoreButton onClick={more} />}
    </div>
  );
}

const numericColumns = new Set<ColumnId>([
  "rank",
  "score",
  "year",
  "cited_by_count",
  "cites_seeds",
  "cited_by_seeds",
  "keyword_rank",
  "semantic_rank",
  "cocitation",
  "coupling",
  "similarity",
  "cited_in_list",
  "excluded_share",
  "methods",
]);

function sortable(id: string): boolean {
  return id !== "check";
}

function compareValues(a: string | number, b: string | number): number {
  if (typeof a === "number" && typeof b === "number") return a - b;
  return collator.compare(String(a), String(b));
}
