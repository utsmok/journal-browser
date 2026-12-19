"use client";

import Link from "next/link";
import { useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useAdminResource } from "@/hooks/use-admin-resource";
import {
  AdminError,
  adminGet,
  type CorrectionDrafts,
  type PinPreview,
  type VenueDiscrepancy,
  type VenueDiscrepancyPage,
} from "@/lib/admin";
import { formatInt } from "@/lib/format";

const PAGE_SIZE = 50;

const FIELD_KEYS: Record<string, string> = {
  apc: "discrepancies.field_apc",
  in_doaj: "discrepancies.field_in_doaj",
  open_access: "discrepancies.field_open_access",
};

const SOURCE_KEYS: Record<string, string> = {
  openalex: "discrepancies.source_openalex",
  doaj: "discrepancies.source_doaj",
  opindx: "discrepancies.source_opindx",
};

const LEVEL_KEYS: Record<string, string> = {
  conflict: "discrepancies.level_conflict",
  minor: "discrepancies.level_minor",
};

export { FIELD_KEYS, LEVEL_KEYS, SOURCE_KEYS };

const MODEL_KEYS: Record<string, string> = {
  gold: "discrepancies.model_gold",
  diamond: "discrepancies.model_diamond",
  open: "discrepancies.model_open",
};

/** A source or field without a message key shows its stored spelling. */
export function labelOf(t: (key: string) => string, keys: Record<string, string>, name: string) {
  return keys[name] ? t(keys[name]) : name;
}

/** Booleans read as Yes and No; an amount reads as "1,600 EUR". */
export function valueText(value: unknown, yes: string, no: string): string {
  if (value === true) return yes;
  if (value === false) return no;
  if (value === null || value === undefined) return "—";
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

/** Loads the correction for one disagreement and puts it on the clipboard. */
function CorrectionButton({
  item,
  token,
  onUnauthorized,
}: {
  item: VenueDiscrepancy;
  token: string;
  onUnauthorized: () => void;
}) {
  const t = useTranslations("admin");
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const [message, setMessage] = useState("");

  async function copy() {
    try {
      const { drafts } = await adminGet<CorrectionDrafts>(
        `/venue-discrepancies/${encodeURIComponent(item.issn_l)}/${item.field}/corrections`,
        token,
      );
      await navigator.clipboard.writeText(Object.values(drafts).join("\n\n"));
      setState("copied");
      setMessage(t("discrepancies.copied"));
    } catch (err) {
      if (err instanceof AdminError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setState("failed");
      setMessage(
        t("discrepancies.copyFailed", {
          message: err instanceof Error ? err.message : String(err),
        }),
      );
    }
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button size="sm" variant="outline" onClick={() => void copy()}>
        {state === "idle" ? t("discrepancies.copyCorrection") : message}
      </Button>
      <span role="status" className="sr-only">
        {state === "idle" ? "" : message}
      </span>
    </span>
  );
}

/** Shows what the next fusion would change if one source were right about
 * the field: the values that move and the OA model that follows. */
function PinPreviewButton({
  item,
  source,
  token,
  onUnauthorized,
}: {
  item: VenueDiscrepancy;
  source: string;
  token: string;
  onUnauthorized: () => void;
}) {
  const t = useTranslations("admin");
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<PinPreview | null>(null);
  const [message, setMessage] = useState("");
  const yes = t("discrepancies.valueYes");
  const no = t("discrepancies.valueNo");
  const model = (name: string | null | undefined) =>
    name ? labelOf(t, MODEL_KEYS, name) : t("discrepancies.model_none");

  async function toggle() {
    if (open) {
      setOpen(false);
      return;
    }
    try {
      const result = await adminGet<PinPreview>(
        `/venue-discrepancies/${encodeURIComponent(item.issn_l)}/${item.field}/preview?source=${encodeURIComponent(source)}`,
        token,
      );
      setPreview(result);
      setMessage("");
      setOpen(true);
    } catch (err) {
      if (err instanceof AdminError && err.status === 401) {
        onUnauthorized();
        return;
      }
      if (err instanceof AdminError && err.status === 404) {
        setMessage(t("discrepancies.previewNoRecord"));
        return;
      }
      setMessage(
        t("discrepancies.previewFailed", {
          message: err instanceof Error ? err.message : String(err),
        }),
      );
    }
  }

  const sameModel = preview !== null && preview.oa_model_before === preview.oa_model_after;
  const unchanged = sameModel && preview.changes.length === 0;

  return (
    <span className="flex basis-full flex-col items-start gap-1">
      <Button size="sm" variant="outline" aria-expanded={open} onClick={() => void toggle()}>
        {t("discrepancies.previewIf", { source: labelOf(t, SOURCE_KEYS, source) })}
      </Button>
      {message && <span className="text-xs text-destructive">{message}</span>}
      {open && preview && (
        <ul className="list-inside list-disc text-xs">
          {unchanged && <li>{t("discrepancies.previewNothing")}</li>}
          {preview.changes.map((change) => (
            <li key={change.field}>
              {t("discrepancies.previewChange", {
                field: labelOf(t, FIELD_KEYS, change.field),
                before: valueText(change.before, yes, no),
                after: valueText(change.after, yes, no),
              })}
            </li>
          ))}
          {!unchanged && sameModel && (
            <li>
              {t("discrepancies.previewModelSame", { model: model(preview.oa_model_before) })}
            </li>
          )}
          {!sameModel && (
            <li>
              {t("discrepancies.previewModel", {
                before: model(preview.oa_model_before),
                after: model(preview.oa_model_after),
              })}
            </li>
          )}
        </ul>
      )}
      <span role="status" className="sr-only">
        {message}
      </span>
    </span>
  );
}

/** Conflicts between OpenAlex and DOAJ per journal field, filtered by the
 * source to tell and the field, with the text to send that source. */
export function DiscrepanciesPanel({
  inst,
  token,
  onUnauthorized,
}: {
  inst: string;
  token: string;
  onUnauthorized: () => void;
}) {
  const t = useTranslations("admin");
  const [source, setSource] = useState("all");
  const [field, setField] = useState("all");
  const [includeMinor, setIncludeMinor] = useState(false);
  const [page, setPage] = useState(0);

  const params = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String(page * PAGE_SIZE),
  });
  if (source !== "all") params.set("source", source);
  if (field !== "all") params.set("field", field);
  if (includeMinor) params.set("include_minor", "true");
  const { data, loading, error } = useAdminResource<VenueDiscrepancyPage>(
    `/venue-discrepancies?${params}`,
    token,
    onUnauthorized,
    "venue discrepancies",
  );
  const items = data?.items ?? [];

  const perSource = new Map<string, number>();
  const perField = new Map<string, number>();
  for (const group of data?.groups ?? []) {
    perSource.set(group.source, (perSource.get(group.source) ?? 0) + group.count);
    perField.set(group.field, (perField.get(group.field) ?? 0) + group.count);
  }
  const allCount = [...perSource.values()].reduce((sum, n) => sum + n, 0);

  const selectCls =
    "rounded-[var(--radius)] border border-input bg-[var(--card)] px-2 py-1 text-xs";

  return (
    <div className="space-y-8">
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold">
            {loading
              ? t("discrepancies.headingLoading")
              : t("discrepancies.headingCount", { count: formatInt(data?.total ?? 0) })}
          </h2>
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <div className="flex items-center gap-2">
              <label htmlFor="discrepancies-source" className="text-muted-foreground">
                {t("discrepancies.sourceLabel")}
              </label>
              <select
                id="discrepancies-source"
                className={selectCls}
                value={source}
                onChange={(e) => {
                  setSource(e.target.value);
                  setPage(0);
                }}
              >
                <option value="all">
                  {t("all")} ({formatInt(allCount)})
                </option>
                {[...perSource].map(([name, count]) => (
                  <option key={name} value={name}>
                    {labelOf(t, SOURCE_KEYS, name)} ({formatInt(count)})
                  </option>
                ))}
              </select>
            </div>
            <div className="flex items-center gap-2">
              <label htmlFor="discrepancies-field" className="text-muted-foreground">
                {t("discrepancies.fieldLabel")}
              </label>
              <select
                id="discrepancies-field"
                className={selectCls}
                value={field}
                onChange={(e) => {
                  setField(e.target.value);
                  setPage(0);
                }}
              >
                <option value="all">
                  {t("all")} ({formatInt(allCount)})
                </option>
                {[...perField].map(([name, count]) => (
                  <option key={name} value={name}>
                    {labelOf(t, FIELD_KEYS, name)} ({formatInt(count)})
                  </option>
                ))}
              </select>
            </div>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={includeMinor}
                onChange={(e) => {
                  setIncludeMinor(e.target.checked);
                  setPage(0);
                }}
              />
              {t("discrepancies.includeMinor")}
            </label>
          </div>
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
        {!loading && !error && items.length === 0 && (
          <p className="text-sm text-muted-foreground">
            {allCount === 0 ? t("discrepancies.empty") : t("discrepancies.emptyFiltered")}
          </p>
        )}
        {!error && items.length > 0 && (
          <Table>
            <caption className="sr-only">{t("discrepancies.caption")}</caption>
            <TableHeader>
              <TableRow>
                <TableHead>{t("discrepancies.colJournal")}</TableHead>
                <TableHead>{t("discrepancies.colField")}</TableHead>
                <TableHead>{t("discrepancies.colValues")}</TableHead>
                <TableHead>{t("discrepancies.colDifference")}</TableHead>
                <TableHead>{t("discrepancies.colAction")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((item) => (
                <TableRow key={`${item.issn_l}:${item.field}`}>
                  <TableCell className="max-w-56">
                    <Link
                      href={`/${inst}/journals/${encodeURIComponent(item.issn_l)}`}
                      className="font-medium underline-offset-2 hover:underline"
                    >
                      {item.title ?? item.issn_l}
                    </Link>
                    {item.title && (
                      <span className="block text-xs text-muted-foreground">{item.issn_l}</span>
                    )}
                  </TableCell>
                  <TableCell className="whitespace-nowrap">
                    {labelOf(t, FIELD_KEYS, item.field)}
                  </TableCell>
                  <TableCell>
                    <dl className="space-y-0.5">
                      {Object.entries(item.values).map(([name, value]) => (
                        <div key={name} className="flex gap-2">
                          <dt className="text-muted-foreground">{labelOf(t, SOURCE_KEYS, name)}</dt>
                          <dd>
                            {valueText(
                              value,
                              t("discrepancies.valueYes"),
                              t("discrepancies.valueNo"),
                            )}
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
                  </TableCell>
                  <TableCell>
                    <div className="flex flex-wrap items-center gap-3">
                      <CorrectionButton item={item} token={token} onUnauthorized={onUnauthorized} />
                      {item.dissent.map((name) => (
                        <PinPreviewButton
                          key={name}
                          item={item}
                          source={name}
                          token={token}
                          onUnauthorized={onUnauthorized}
                        />
                      ))}
                      {item.dissent.map((name) => {
                        const url = item.fix_at[name]?.url;
                        return url ? (
                          <a
                            key={name}
                            href={url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-sm underline underline-offset-2"
                          >
                            {t("discrepancies.reportTo", {
                              source: labelOf(t, SOURCE_KEYS, name),
                            })}
                          </a>
                        ) : null;
                      })}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {!error && data && data.total > PAGE_SIZE && (
          <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
            <p className="text-muted-foreground">
              {t("discrepancies.range", {
                from: formatInt(page * PAGE_SIZE + 1),
                to: formatInt(Math.min((page + 1) * PAGE_SIZE, data.total)),
                total: formatInt(data.total),
              })}
            </p>
            <div className="flex gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={page === 0}
                onClick={() => setPage(page - 1)}
              >
                {t("discrepancies.previous")}
              </Button>
              <Button
                variant="outline"
                size="sm"
                disabled={(page + 1) * PAGE_SIZE >= data.total}
                onClick={() => setPage(page + 1)}
              >
                {t("discrepancies.next")}
              </Button>
            </div>
          </div>
        )}
      </section>
      {data && data.agreement.length > 0 && (
        <section className="space-y-3">
          <div>
            <h2 className="text-lg font-semibold">{t("discrepancies.agreementTitle")}</h2>
            <p className="mt-1 text-sm text-muted-foreground">{t("discrepancies.agreementLede")}</p>
          </div>
          <Table>
            <caption className="sr-only">{t("discrepancies.agreementCaption")}</caption>
            <TableHeader>
              <TableRow>
                <TableHead>{t("discrepancies.agreementColField")}</TableHead>
                <TableHead>{t("discrepancies.agreementColCompared")}</TableHead>
                <TableHead>{t("discrepancies.agreementColAgreed")}</TableHead>
                <TableHead>{t("discrepancies.agreementColMinor")}</TableHead>
                <TableHead>{t("discrepancies.agreementColConflict")}</TableHead>
                <TableHead>{t("discrepancies.agreementColRate")}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.agreement.map((row) => (
                <TableRow key={`${row.field}:${row.left}:${row.right}`}>
                  <TableCell className="whitespace-nowrap">
                    {labelOf(t, FIELD_KEYS, row.field)}
                    <span className="block text-xs text-muted-foreground">
                      {t("discrepancies.agreementSources", {
                        left: labelOf(t, SOURCE_KEYS, row.left),
                        right: labelOf(t, SOURCE_KEYS, row.right),
                      })}
                    </span>
                  </TableCell>
                  <TableCell>{formatInt(row.compared)}</TableCell>
                  <TableCell>{formatInt(row.agreed)}</TableCell>
                  <TableCell>{formatInt(row.minor)}</TableCell>
                  <TableCell>{formatInt(row.conflicted)}</TableCell>
                  <TableCell className="whitespace-nowrap">
                    {row.rate == null ? "—" : `${Math.round(row.rate * 1000) / 10}%`}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </section>
      )}
    </div>
  );
}
