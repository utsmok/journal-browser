"use client";

import { SortHead as SharedSortHead } from "@/components/ui/sort-head";

import { COLUMN_SORTS } from "@/lib/search-config";

/** Column → backend sort key + natural direction; defaults to the journal
 * search table's specs so journals callers need no prop. */
type SortSpecs = Record<string, { key: string; natural: "asc" | "desc" }>;

/** Adapter that maps the search pages' sort state onto the shared sort
 * button (`components/ui/sort-head.tsx`). */
export function SortHead({
  columnId,
  label,
  state,
  hint,
}: {
  columnId: string;
  label: string;
  state: {
    sort?: string | null;
    dir: "asc" | "desc" | null;
    cycleSort: (columnId: string) => void;
    disabled?: boolean;
    specs?: SortSpecs;
  };
  hint?: string;
}) {
  // Semantic ranking ignores sort params, so the buttons would lie.
  if (state.disabled)
    return <span className="inline-flex items-center gap-1 opacity-60">{label}</span>;
  const spec = (state.specs ?? COLUMN_SORTS)[columnId];
  const active = !!spec && state.sort === spec.key;
  const direction = active ? (state.dir ?? spec!.natural) : null;
  return (
    <SharedSortHead
      label={label}
      hint={hint}
      direction={direction}
      natural={spec?.natural}
      onClick={() => state.cycleSort(columnId)}
    />
  );
}
