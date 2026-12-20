import { formatInt } from "@/lib/format";

/**
 * Shared label plumbing of the venue and Opindx disagreement tables (the
 * admin panels and the public discrepancies page): message keys per field,
 * source, and level, and the value rendering they share. Pure module, so a
 * page can import it without shipping another section's messages.
 */

const FIELD_KEYS: Record<string, string> = {
  apc: "discrepancies.field_apc",
  "has_apc.apc_prices": "discrepancies.field_has_apc",
  in_doaj: "discrepancies.field_in_doaj",
  open_access: "discrepancies.field_open_access",
};

const SOURCE_KEYS: Record<string, string> = {
  openalex: "discrepancies.source_openalex",
  doaj: "discrepancies.source_doaj",
  opindx: "discrepancies.source_opindx",
  openapc: "discrepancies.source_openapc",
  jufo: "discrepancies.source_jufo",
  jct: "discrepancies.source_jct",
};

const LEVEL_KEYS: Record<string, string> = {
  conflict: "discrepancies.level_conflict",
  minor: "discrepancies.level_minor",
};

const MODEL_KEYS: Record<string, string> = {
  gold: "discrepancies.model_gold",
  diamond: "discrepancies.model_diamond",
  open: "discrepancies.model_open",
};

export { FIELD_KEYS, LEVEL_KEYS, MODEL_KEYS, SOURCE_KEYS };

/** A source or field without a message key shows its stored spelling. */
export function labelOf(t: (key: string) => string, keys: Record<string, string>, name: string) {
  return keys[name] ? t(keys[name]) : name;
}

/** Booleans read as Yes and No; an amount reads as "1,600 EUR"; a list
 * of amounts reads as "1,600 EUR, 1,800 USD". */
export function valueText(value: unknown, yes: string, no: string): string {
  if (value === true) return yes;
  if (value === false) return no;
  if (value === null || value === undefined) return "—";
  if (Array.isArray(value)) return value.map((v) => valueText(v, yes, no)).join(", ");
  if (typeof value === "object") {
    const amount = value as { value?: number | null; currency?: string | null };
    if (typeof amount.value === "number") {
      return amount.currency
        ? `${formatInt(amount.value)} ${amount.currency}`
        : formatInt(amount.value);
    }
    return JSON.stringify(value);
  }
  return String(value);
}
