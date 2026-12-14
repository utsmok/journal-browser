/**
 * The publication-year lens persists per institution in localStorage and is
 * mirrored into a cookie, so the server render can start with the visitor's
 * saved span instead of firing a wasted unscoped fetch first. This module
 * stays free of client hooks: the root layout parses the cookie on the
 * server.
 */

/** Selected publication-year span for one institution; either side may be open. */
export type YearRange = { from?: number; to?: number };

/** One range per institution scope key. */
export type StoredRanges = Record<string, YearRange>;

export const YEAR_RANGE_COOKIE = "jb-year-range";

const COOKIE_MAX_AGE = 60 * 60 * 24 * 365;

/**
 * Strict parse of the stored ranges: a plain object mapping non-empty keys
 * to { from?, to? } integer bounds, nothing else. Any malformed or hostile
 * payload means no ranges, never a partial guess.
 */
export function parseStoredYearRanges(raw: string | undefined): StoredRanges {
  if (!raw) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return {};
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) return {};
  const out: StoredRanges = {};
  for (const [key, value] of Object.entries(parsed)) {
    if (key === "" || value === null || typeof value !== "object" || Array.isArray(value))
      return {};
    const entry = value as Record<string, unknown>;
    const range: YearRange = {};
    for (const side of ["from", "to"] as const) {
      const bound = entry[side];
      if (bound === undefined) continue;
      if (typeof bound !== "number" || !Number.isInteger(bound)) return {};
      range[side] = bound;
    }
    if (Object.keys(entry).some((k) => k !== "from" && k !== "to")) return {};
    if (range.from !== undefined || range.to !== undefined) out[key] = range;
  }
  return out;
}

/** `document.cookie` attribute string: one year, or expiry once the last
 * range is removed. */
export function serializeYearRangesCookie(ranges: StoredRanges): string {
  const empty = Object.keys(ranges).length === 0;
  const value = empty ? "" : encodeURIComponent(JSON.stringify(ranges));
  return `${YEAR_RANGE_COOKIE}=${value}; Path=/; Max-Age=${empty ? 0 : COOKIE_MAX_AGE}; SameSite=Lax`;
}
