import type { CitedSearchParams } from "@/lib/api";
import type { components } from "@/lib/api-types";

export type CitedUnitProfileLevel = "faculty" | "group" | "institute";
export type CitedMixPeriods = components["schemas"]["CitedMixPeriods"];
export type CitedOaSplit = components["schemas"]["CitedOaSplit"];

/** The unit the Units view should profile: the API defaults the level to
 * faculty when the URL has no `level`, and a multi unit filter profiles
 * its first value. */
export function profileTarget(filters: CitedSearchParams): {
  level: CitedUnitProfileLevel;
  unit: string | undefined;
} {
  return {
    level: filters.level ?? "faculty",
    unit: filters.units?.[0] || undefined,
  };
}

/** Y domain of a small multiple, scaled to the data instead of pinned to
 * a fixed range, with 8% padding on both ends. Nulls drop out; an empty
 * or constant series still gets a usable span. */
export function smallMultipleDomain(values: (number | null)[]): { lo: number; hi: number } {
  const nums = values.filter((v): v is number => v !== null && Number.isFinite(v));
  if (nums.length === 0) return { lo: 0, hi: 1 };
  const lo = Math.min(...nums);
  const hi = Math.max(...nums);
  if (lo === hi) {
    const span = Math.abs(lo) > 0 ? Math.abs(lo) * 0.1 : 0.5;
    return { lo: lo - span, hi: hi + span };
  }
  const pad = (hi - lo) * 0.08;
  return { lo: lo - pad, hi: hi + pad };
}

/** Share of a split that is open access at some level (gold, hybrid,
 * diamond, bronze or green), as a fraction of all references; 0 when the
 * split carries no references. */
export function oaShareOf(split: CitedOaSplit): number {
  const total =
    split.gold +
    split.hybrid +
    split.diamond +
    split.bronze +
    split.green +
    split.closed +
    split.unknown;
  if (total === 0) return 0;
  const open = split.gold + split.hybrid + split.diamond + split.bronze + split.green;
  return open / total;
}

/** Compact inclusive year-range labels for the two journal-mix periods,
 * for table headers and captions. */
export function mixPeriodLabel(p: CitedMixPeriods): { a: string; b: string } {
  return { a: `${p.a_from}–${p.a_to}`, b: `${p.b_from}–${p.b_to}` };
}
