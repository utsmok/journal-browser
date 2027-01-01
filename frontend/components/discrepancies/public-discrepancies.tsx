"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { StatusMessage } from "@/components/ui/status-message";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { ApiError, apiGet } from "@/lib/api";
import { labelOf, valueText } from "@/lib/discrepancy-labels";
import { formatInt } from "@/lib/format";

import type { components } from "@/lib/api-types";

const PAGE_SIZE = 50;

// The public page names fields and sources in its own voice, so its label
// keys are its own; the admin panels share theirs in the same module.
const FIELD_KEYS: Record<string, string> = {
  apc: "field_apc",
  "has_apc.apc_prices": "field_has_apc",
  in_doaj: "field_in_doaj",
  open_access: "field_open_access",
  homepage: "field_homepage",
  country: "field_country",
  publisher: "field_publisher",
  name: "field_name",
};

const SOURCE_KEYS: Record<string, string> = {
  openalex: "source_openalex",
  doaj: "source_doaj",
  jufo: "source_jufo",
  jct: "source_jct",
  issn: "source_issn",
  crossref: "source_crossref",
  wikidata: "source_wikidata",
};

const LEVEL_KEYS: Record<string, string> = {
  conflict: "level_conflict",
  minor: "level_minor",
};

// What a minor difference means depends on the field's comparison.
const MINOR_KEYS: Record<string, string> = {
  homepage: "level_minor_homepage",
  name: "level_minor_name",
  publisher: "level_minor_name",
};

type Schemas = components["schemas"];
type PublicDiscrepancyPage = Schemas["PublicDiscrepancyPageOut"];
type VenueDiscrepancy = Schemas["VenueDiscrepancyOut"];
type HomepageLink = Schemas["HomepageLinkOut"];
type CorrectionDrafts = Schemas["CorrectionDraftsOut"];

/** The link check of a homepage that does not load or moved to another site. */
function linkText(
  t: (key: string, values?: Record<string, string | number>) => string,
  link: HomepageLink,
) {
  if (link.state === "moved") return t("linkMoved", { site: link.moved_to ?? "" });
  return link.status != null ? t("linkDeadStatus", { status: link.status }) : t("linkDead");
}

/** Loads the report text for one verified disagreement and puts it on the
 * clipboard; the drafts are read-only renders of what to send each source. */
function CorrectionButton({ item }: { item: VenueDiscrepancy }) {
  const t = useTranslations("discrepancies");
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const [message, setMessage] = useState("");

  async function copy() {
    try {
      const { drafts } = await apiGet<CorrectionDrafts>(
        `/public/discrepancies/${encodeURIComponent(item.issn_l)}/${item.field}/corrections`,
      );
      await navigator.clipboard.writeText(Object.values(drafts).join("\n\n"));
      setState("copied");
      setMessage(t("copied"));
    } catch (err) {
      console.error(err);
      setState("failed");
      setMessage(t("copyFailed"));
    }
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button size="sm" variant="outline" onClick={() => void copy()}>
        {t("copyCorrection")}
      </Button>
      <span role="status" className="text-xs text-muted-foreground">
        {state === "idle" ? "" : message}
      </span>
    </span>
  );
}

/** The verified source disagreements anyone can read: filters, one table,
 * the withheld counts, and the report text per source. No login and no
 * curation actions; the admin surface keeps those. */
export function PublicDiscrepancies() {
  const t = useTranslations("discrepancies");
  const [source, setSource] = useState("all");
  const [field, setField] = useState("all");
  const [includeMinor, setIncludeMinor] = useState(false);
  const [page, setPage] = useState(0);
  const [data, setData] = useState<PublicDiscrepancyPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [notVerified, setNotVerified] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const params = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String(page * PAGE_SIZE),
  });
  if (source !== "all") params.set("source", source);
  if (field !== "all") params.set("field", field);
  if (includeMinor) params.set("include_minor", "true");
  const query = params.toString();

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    apiGet<PublicDiscrepancyPage>(`/public/discrepancies?${query}`, undefined, controller.signal)
      .then((result) => {
        setData(result);
        setError(null);
        setNotVerified(false);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        if (err instanceof ApiError && err.status === 404) {
          setError(null);
          setNotVerified(true);
        } else {
          console.error("disagreement list failed:", err);
          setError(t("loadFailed"));
          setNotVerified(false);
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [query, t]);

  const items = data?.items ?? [];
  const summary = data?.summary;
  const perSource = new Map<string, number>();
  const perField = new Map<string, number>();
  for (const group of data?.groups ?? []) {
    perSource.set(group.source, (perSource.get(group.source) ?? 0) + group.count);
    perField.set(group.field, (perField.get(group.field) ?? 0) + group.count);
  }
  // Each listed row has one field, so the field counts add up to the rows
  // at the selected level; the source counts do not, as a row can name two
  // dissenting sources.
  const allCount = [...perField.values()].reduce((sum, n) => sum + n, 0);
  // Without the checkbox the list holds conflicts only; the rest of the
  // confirmed rows are the hidden small differences.
  const hiddenMinor =
    summary && !includeMinor ? summary.confirmed + summary.confirmed_absent - allCount : 0;

  const selectCls =
    "rounded-[var(--radius)] border border-input bg-[var(--card)] px-2 py-1 text-xs";

  return (
    <div className="mx-auto max-w-screen-2xl space-y-6 px-4 py-10">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold">{t("heading")}</h1>
        <p className="max-w-3xl text-sm text-muted-foreground">{t("lede")}</p>
        <p className="max-w-3xl text-sm text-muted-foreground">
          {t.rich("register", {
            link: (chunk) => (
              <a
                href="https://utsmok.github.io/metadata-issues/"
                className="text-[var(--primary-text)] underline underline-offset-2"
              >
                {chunk}
              </a>
            ),
          })}
        </p>
        {summary && (
          <p className="text-sm text-muted-foreground">
            {t("verifiedNote", {
              confirmed: formatInt(summary.confirmed + summary.confirmed_absent),
              total: formatInt(summary.rows_total),
            })}
            {summary.mismatched + summary.payload_missing > 0 &&
              ` ${t("withheld", {
                mismatched: formatInt(summary.mismatched),
                missing: formatInt(summary.payload_missing),
              })}`}
            {hiddenMinor > 0 &&
              ` ${t("hiddenMinor", { shown: formatInt(allCount), hidden: formatInt(hiddenMinor) })}`}
          </p>
        )}
      </header>
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <div className="flex items-center gap-2">
          <label htmlFor="public-discrepancies-source" className="text-muted-foreground">
            {t("sourceLabel")}
          </label>
          <select
            id="public-discrepancies-source"
            className={selectCls}
            value={source}
            onChange={(e) => {
              setSource(e.target.value);
              setPage(0);
            }}
          >
            <option value="all">{t("all", { count: formatInt(allCount) })}</option>
            {[...perSource].map(([name, count]) => (
              <option key={name} value={name}>
                {labelOf(t, SOURCE_KEYS, name)} ({formatInt(count)})
              </option>
            ))}
          </select>
        </div>
        <div className="flex items-center gap-2">
          <label htmlFor="public-discrepancies-field" className="text-muted-foreground">
            {t("fieldLabel")}
          </label>
          <select
            id="public-discrepancies-field"
            className={selectCls}
            value={field}
            onChange={(e) => {
              setField(e.target.value);
              setPage(0);
            }}
          >
            <option value="all">{t("all", { count: formatInt(allCount) })}</option>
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
          {t("includeMinor")}
        </label>
      </div>
      <StatusMessage variant="error" className="text-sm">
        {error}
      </StatusMessage>
      <StatusMessage variant="status" className="text-sm text-muted-foreground">
        {loading
          ? t("loading")
          : !error && items.length === 0
            ? allCount === 0
              ? t("empty")
              : t("emptyFiltered")
            : null}
      </StatusMessage>
      <StatusMessage variant="status" className="text-sm text-muted-foreground">
        {!loading && notVerified ? t("notVerified") : null}
      </StatusMessage>
      {!error && items.length > 0 && (
        <Table>
          <caption className="sr-only">{t("caption")}</caption>
          <TableHeader>
            <TableRow>
              <TableHead>{t("colJournal")}</TableHead>
              <TableHead>{t("colField")}</TableHead>
              <TableHead>{t("colValues")}</TableHead>
              <TableHead>{t("colDifference")}</TableHead>
              <TableHead>{t("colCorrection")}</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((item) => {
              // No source to correct when no homepage on the row loads.
              const allDead = Object.keys(item.values).every(
                (name) => item.links?.[name]?.state === "dead",
              );
              return (
                <TableRow key={`${item.issn_l}:${item.field}`}>
                  <TableCell className="max-w-56">
                    <span className="font-medium">{item.title ?? item.issn_l}</span>
                    <span className="block text-xs text-muted-foreground">{item.issn_l}</span>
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
                            {valueText(value, t("valueYes"), t("valueNo"))}
                            {item.chosen.includes(name) && (
                              <span className="ml-1 text-xs text-muted-foreground">
                                ({t("kept")})
                              </span>
                            )}
                            {!allDead && item.dissent.includes(name) && (
                              <span className="ml-1 text-xs text-muted-foreground">
                                {/* A value that fails the field's check, or a homepage
                                    that no longer loads or moved, is wrong. */}
                                (
                                {item.rejected[name] || item.links?.[name]
                                  ? t("error")
                                  : t("differs")}
                                )
                              </span>
                            )}
                            {item.rejected?.[name] && (
                              <span className="block text-xs text-muted-foreground">
                                {item.rejected[name]}
                              </span>
                            )}
                            {item.links?.[name] && (
                              <span className="ml-1 text-xs text-muted-foreground">
                                {linkText(t, item.links[name])}
                              </span>
                            )}
                          </dd>
                        </div>
                      ))}
                    </dl>
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-xs">
                    {item.level === "minor" && MINOR_KEYS[item.field]
                      ? t(MINOR_KEYS[item.field])
                      : labelOf(t, LEVEL_KEYS, item.level)}
                    {item.evidence && (
                      <span className="mt-1 block max-w-40 whitespace-normal text-muted-foreground">
                        {item.evidence}
                      </span>
                    )}
                  </TableCell>
                  <TableCell>
                    {allDead ? (
                      <p className="max-w-48 text-xs text-muted-foreground">
                        {t("noWorkingHomepage")}
                      </p>
                    ) : (
                      <div className="flex flex-wrap items-center gap-3">
                        <CorrectionButton item={item} />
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
                              {t("reportTo", {
                                source: labelOf(t, SOURCE_KEYS, name),
                              })}
                            </a>
                          ) : null;
                        })}
                      </div>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      )}
      {!error && data && data.total > PAGE_SIZE && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
          <p className="text-muted-foreground">
            {t("range", {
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
              {t("previous")}
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={(page + 1) * PAGE_SIZE >= data.total}
              onClick={() => setPage(page + 1)}
            >
              {t("next")}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
