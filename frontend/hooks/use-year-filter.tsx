"use client";

import { usePathname } from "next/navigation";
import * as React from "react";

import { useInstitutionsDirectory } from "./use-api";
import { useInstitution, useInstitutionRow } from "./use-institution";
import { useSiteMeta } from "./use-site-meta";
import { instFromSegment } from "@/lib/global-segments";

import {
  type StoredRanges,
  type YearRange,
  YEAR_RANGE_COOKIE as STORAGE_KEY,
  parseStoredYearRanges,
  serializeYearRangesCookie,
} from "@/lib/year-range-cookie";

/**
 * Global publication-year lens. One selected {from, to} span per
 * institution, persisted in localStorage and a cookie and shared through
 * context so every data fetch (and the header control) reads the same
 * value. When the span is unset, {year_from, year_to} are undefined and
 * fetches run over the institution's full data window, exactly as before.
 */

const YearRangeContext = React.createContext<{
  inst: string;
  range: YearRange | null;
  setRange: (range: YearRange | null) => void;
}>({ inst: "", range: null, setRange: () => {} });

/** Institution scope for stored ranges, resolved like useSiteMeta so the
 * root-level provider and the [inst] pages agree on the storage slot. */
function useYearInst(): string {
  const ctxInst = useInstitution();
  const seg = (usePathname() ?? "/").split("/")[1] ?? "";
  return ctxInst || instFromSegment(seg);
}

export function YearFilterProvider({
  children,
  initialRanges,
}: {
  children: React.ReactNode;
  /** Ranges parsed from the jb-year-range cookie by the root layout, so
   * the first client render already fetches with the saved span. */
  initialRanges?: StoredRanges;
}) {
  const inst = useYearInst();
  const [stored, setStored] = React.useState<StoredRanges>(() => initialRanges ?? {});

  // After mount, reconcile the two stores: the cookie is what the server
  // read, localStorage is what earlier versions (and other tabs) wrote.
  // Whatever differs is mirrored, so every load after this one starts
  // synced no matter which store the user last wrote.
  React.useEffect(() => {
    const saved = initialRanges ?? {};
    let local: StoredRanges = {};
    try {
      local = parseStoredYearRanges(localStorage.getItem(STORAGE_KEY) ?? undefined);
    } catch {
      // storage unavailable: the cookie from the server render still applies
    }
    if (Object.keys(saved).length > 0) {
      setStored((prev) => (JSON.stringify(prev) === JSON.stringify(saved) ? prev : saved));
      if (JSON.stringify(local) !== JSON.stringify(saved)) {
        try {
          localStorage.setItem(STORAGE_KEY, JSON.stringify(saved));
        } catch {
          // storage unavailable: the cookie still applies on the next load
        }
      }
      return;
    }
    if (Object.keys(local).length === 0) return;
    // localStorage-only user from before the cookie existed: adopt the
    // stored ranges and write the cookie, so future loads start with them.
    setStored(local);
    document.cookie = serializeYearRangesCookie(local);
  }, [initialRanges]);

  const setRange = React.useCallback(
    (range: YearRange | null) => {
      setStored((prev) => {
        const next = { ...prev };
        if (range && (range.from !== undefined || range.to !== undefined)) next[inst] = range;
        else delete next[inst];
        try {
          localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
        } catch {
          // storage unavailable (private mode): the choice lives for the session only
        }
        // The cookie mirrors localStorage so the next server render starts
        // with the same span; empty ranges expire it again.
        document.cookie = serializeYearRangesCookie(next);
        return next;
      });
    },
    [inst],
  );

  const value = React.useMemo(
    () => ({ inst, range: stored[inst] ?? null, setRange }),
    [inst, stored, setRange],
  );
  return <YearRangeContext.Provider value={value}>{children}</YearRangeContext.Provider>;
}

/** Bounds of the institution's data: window start (freshness → directory)
 * and window end (directory row, else the current year). */
export function useYearBounds(): { start?: number; end?: number } {
  const inst = useYearInst();
  const site = useSiteMeta();
  const providedRow = useInstitutionRow(inst);
  const queriedRow = useInstitutionsDirectory().data?.find((i) => i.code === inst);
  const row = providedRow ?? queriedRow;
  return {
    start: site.windowStart,
    end: row?.data_window_end ?? new Date().getFullYear(),
  };
}

/**
 * The span actually in force: the stored selection clamped into the data
 * window (and the API's 1900–2100 validation range). An empty selection or
 * one that clamps to nothing counts as off. The backend clamps the same
 * way; doing it here too keeps the client-side per-year sums consistent
 * with what the server returns.
 */
export function effectiveYearRange(
  range: YearRange | null,
  bounds?: { start?: number; end?: number },
): { from: number; to: number } | null {
  if (!range) return null;
  const lo = Math.max(1900, bounds?.start ?? 1900);
  const hi = Math.min(2100, bounds?.end ?? 2100);
  if (lo > hi) return null;
  const from = range.from === undefined ? lo : Math.min(Math.max(range.from, lo), hi);
  const to = range.to === undefined ? hi : Math.min(Math.max(range.to, lo), hi);
  if (from > to) return null;
  return { from, to };
}

/** Per-institution year lens: the institution scope the range belongs to,
 * query params for fetches (both undefined when off), the raw stored
 * selection, and its setter. */
export function useYearRange(): {
  inst: string;
  year_from: number | undefined;
  year_to: number | undefined;
  range: YearRange | null;
  setRange: (range: YearRange | null) => void;
} {
  const { inst, range, setRange } = React.useContext(YearRangeContext);
  const bounds = useYearBounds();
  const active = effectiveYearRange(range, bounds);
  const isFullWindow =
    active !== null &&
    bounds.start !== undefined &&
    bounds.end !== undefined &&
    active.from <= bounds.start &&
    active.to >= bounds.end;
  return {
    inst,
    year_from: isFullWindow ? undefined : active?.from,
    year_to: isFullWindow ? undefined : active?.to,
    range,
    setRange,
  };
}

/** Query-string fragment for the active range ("?year_from=…" or, to
 * append to an existing query, "&year_from=…"); "" when the lens is off. */
export function yearQuery(
  joiner: string,
  year_from: number | undefined,
  year_to: number | undefined,
): string {
  const params = new URLSearchParams();
  if (year_from !== undefined) params.set("year_from", String(year_from));
  if (year_to !== undefined) params.set("year_to", String(year_to));
  const qs = params.toString();
  return qs ? `${joiner}${qs}` : "";
}
