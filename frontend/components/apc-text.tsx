"use client";

import { useTranslations } from "next-intl";

import { Hint } from "@/components/ui/hint";
import { apcStatsText, apcSummary, type ApcFields } from "@/lib/format";

/**
 * The APC of one journal in a list. A publisher list price is shown as
 * such. Without one, the range of amounts that institutions paid (OpenAPC)
 * is shown and marked "paid", so that a paid mean never passes for a list
 * price. The tooltips name the dataset and the year.
 */
export function ApcText({ apc, className }: { apc: ApcFields; className?: string }) {
  const t = useTranslations("common");
  const s = apcSummary(apc);

  if (s.kind === "list" && s.amount != null) {
    const source = s.source ?? "";
    const year = s.year ?? "—";
    const title =
      s.original !== null
        ? t("apc.listConvertedTitle", { amount: s.amount, source, year, original: s.original })
        : s.currency !== "EUR"
          ? t("apc.listNoRateTitle", {
              amount: s.amount,
              source,
              year,
              currency: s.currency ?? "",
            })
          : t("apc.listTitle", { amount: s.amount, source, year });
    return (
      <span className={`whitespace-nowrap tabular-nums ${className ?? ""}`}>
        <Hint content={title}>{s.amount}</Hint>
      </span>
    );
  }
  if (s.kind === "paid" && s.amount != null && s.paid != null) {
    const detail = apc.apc_stats.length > 0 ? apcStatsText(apc.apc_stats) : "";
    const { period, count } = s.paid;
    const paidTitle =
      count != null
        ? t("apc.paidTitle", { range: s.amount, year: period, mean: s.paid.amount, count })
        : t("apc.paidTitleNoCount", { range: s.amount, year: period, mean: s.paid.amount });
    return (
      <span className={`inline-flex items-center gap-1 whitespace-nowrap ${className ?? ""}`}>
        <span className="tabular-nums">
          <Hint content={detail || paidTitle}>{s.amount}</Hint>
        </span>
        <span className="text-[11px] text-[var(--muted-foreground)]">
          <Hint content={paidTitle}>{t("apc.paidLabel")}</Hint>
        </span>
        {detail && (
          <Hint content={t("apc.paidDetail", { detail })}>
            <span
              className="cursor-help rounded-full border border-[var(--muted-foreground)]/50 px-[5px] text-[10px] leading-[14px] text-[var(--muted-foreground)]"
              aria-label={t("apc.paidAria")}
            >
              ?
            </span>
          </Hint>
        )}
      </span>
    );
  }
  return <span className={`text-[var(--muted-foreground)] ${className ?? ""}`}>{"—"}</span>;
}
