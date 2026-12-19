"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";

import {
  FIELD_KEYS,
  labelOf,
  LEVEL_KEYS,
  SOURCE_KEYS,
  valueText,
} from "@/components/admin/discrepancies-table";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useAdminResource } from "@/hooks/use-admin-resource";
import { type OpindxDiscrepancy, type OpindxDiscrepancyPage } from "@/lib/admin";
import { formatInt } from "@/lib/format";

/** One journal field where Opindx and OpenAlex disagree: both sides'
 * values with the fusion's pick, and who dissents. */
function OpindxRow({ item, inst }: { item: OpindxDiscrepancy; inst: string }) {
  const t = useTranslations("admin");
  const yes = t("discrepancies.valueYes");
  const no = t("discrepancies.valueNo");

  return (
    <TableRow>
      <TableCell className="max-w-56">
        {item.issn_l ? (
          <Link
            href={`/${inst}/journals/${encodeURIComponent(item.issn_l)}`}
            className="font-medium underline-offset-2 hover:underline"
          >
            {item.title ?? item.issn_l}
          </Link>
        ) : (
          <span className="font-medium">{item.title ?? item.canonical_journal_key}</span>
        )}
        {item.issn_l && <span className="block text-xs text-muted-foreground">{item.issn_l}</span>}
      </TableCell>
      <TableCell className="whitespace-nowrap">{labelOf(t, FIELD_KEYS, item.field)}</TableCell>
      <TableCell>
        <dl className="space-y-0.5">
          {Object.entries(item.values).map(([name, value]) => (
            <div key={name} className="flex gap-2">
              <dt className="text-muted-foreground">{labelOf(t, SOURCE_KEYS, name)}</dt>
              <dd>
                {valueText(value, yes, no)}
                {item.chosen.includes(name) && (
                  <span className="ml-1 text-xs text-muted-foreground">
                    ({t("discrepancies.kept")})
                  </span>
                )}
              </dd>
            </div>
          ))}
        </dl>
      </TableCell>
      <TableCell className="whitespace-nowrap text-xs">
        {labelOf(t, LEVEL_KEYS, item.level)}
        {item.dissent.length > 0 && (
          <span className="block text-muted-foreground">
            {t("discrepancies.opindxDissent", {
              sources: item.dissent.map((name) => labelOf(t, SOURCE_KEYS, name)).join(", "),
            })}
          </span>
        )}
      </TableCell>
    </TableRow>
  );
}

/** Where the Opindx OJF scores and the stored OpenAlex record disagree,
 * for the newest score year the Opindx harvest produced. The endpoint has
 * no pagination or filters: one list, built per cache epoch. */
export function OpindxDiscrepanciesPanel({
  inst,
  token,
  onUnauthorized,
}: {
  inst: string;
  token: string;
  onUnauthorized: () => void;
}) {
  const t = useTranslations("admin");
  const { data, loading, error } = useAdminResource<OpindxDiscrepancyPage>(
    "/opindx-discrepancies",
    token,
    onUnauthorized,
    "opindx discrepancies",
  );
  const items = data?.items ?? [];

  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-lg font-semibold">
          {loading
            ? t("discrepancies.opindxHeadingLoading")
            : t("discrepancies.opindxHeadingCount", { count: formatInt(data?.total ?? 0) })}
        </h2>
        {data && (
          <p className="mt-1 text-sm text-muted-foreground">
            {t("discrepancies.opindxLede", { year: String(data.score_year) })}
          </p>
        )}
      </div>
      {error && <p className="text-sm text-destructive">{error}</p>}
      {!loading && !error && items.length === 0 && (
        <p className="text-sm text-muted-foreground">{t("discrepancies.opindxEmpty")}</p>
      )}
      {!error && items.length > 0 && (
        <Table>
          <caption className="sr-only">{t("discrepancies.opindxCaption")}</caption>
          <TableHeader>
            <TableRow>
              <TableHead>{t("discrepancies.colJournal")}</TableHead>
              <TableHead>{t("discrepancies.colField")}</TableHead>
              <TableHead>{t("discrepancies.colValues")}</TableHead>
              <TableHead>{t("discrepancies.colDifference")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((item) => (
              <OpindxRow
                key={`${item.canonical_journal_key}:${item.field}`}
                item={item}
                inst={inst}
              />
            ))}
          </TableBody>
        </Table>
      )}
    </section>
  );
}
