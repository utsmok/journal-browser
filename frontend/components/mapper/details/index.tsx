"use client";

/**
 * Right panel of the Results tab (docs/dev/lit-wizard/REVAMP.md): the
 * focused paper's full record, its score with every signal, the reasons
 * it is in the list, how each method found it, and the actions. Opens
 * when a results view sets a focus; Escape closes it.
 */
import Link from "next/link";
import { X } from "lucide-react";
import { useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";
import * as React from "react";

import { useProject } from "@/components/mapper/workspace/project-context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { mapperGet, type MapperWork } from "@/lib/mapper/api";
import { reasonText } from "@/lib/mapper/reasons";
import { StartError } from "@/components/mapper/start-error";
import { useResultActions } from "@/lib/mapper/result-actions";
import { useResultsView, type ResultRow, type ResultSignals } from "@/lib/mapper/results";

/** JSON payloads of the mapper API reach this module as loosely typed
 * dicts; one guard keeps the field reads checked. */
function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

const text = (value: unknown): string => (typeof value === "string" ? value : "");

function authorName(author: unknown): string {
  const record = asRecord(author);
  const name = text(record["name"]);
  if (name) return name;
  return [text(record["given"]), text(record["family"])].filter(Boolean).join(" ");
}

function topicChip(topic: unknown): string {
  const record = asRecord(topic);
  return text(record["display_name"]) || text(record["name"]) || text(record["title"]);
}

export function DetailsPanel() {
  const { focused } = useResultsView();
  if (focused === null) return null;
  return <FocusedDetails key={focused} workId={focused} />;
}

function FocusedDetails({ workId }: { workId: number }) {
  const t = useTranslations("mapperWorkspace");
  const tReasons = useTranslations("mapperResults");
  const { project } = useProject();
  const projectId = project.id;
  const { focus, byId, data } = useResultsView();
  const { setState, expand } = useResultActions(projectId);
  const row = byId.get(workId) ?? null;

  // Escape closes the panel.
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") focus(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [focus]);

  const work = useQuery({
    queryKey: ["mapper", "work", workId],
    queryFn: ({ signal }) => mapperGet<MapperWork>(`/works/${workId}`, undefined, signal),
  });

  const stateLabel: Record<ResultRow["state"], string> = {
    core: t("details.stateSeed"),
    included: t("details.stateKept"),
    candidate: t("details.stateCandidate"),
    excluded: t("details.stateExcluded"),
  };

  const authors = (work.data?.authors ?? []).map(authorName).filter(Boolean);
  const citedBy = asRecord(work.data?.cited_by);
  const citations = Object.entries(citedBy)
    .filter(([, count]) => typeof count === "number" && count > 0)
    .map(([source, count]) => t("details.citedBy", { count: count as number, source }));

  return (
    <aside
      aria-label={t("details.title")}
      className="flex w-100 shrink-0 flex-col overflow-hidden border-l border-[var(--border)] bg-[var(--card)]"
    >
      <div className="flex items-start justify-between gap-2 border-b border-[var(--border)] px-3 py-2">
        <h2 className="text-sm font-semibold">{t("details.title")}</h2>
        <button
          type="button"
          aria-label={t("details.close")}
          onClick={() => focus(null)}
          className="rounded-[var(--radius)] p-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
        >
          <X className="size-4" aria-hidden />
        </button>
      </div>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-3 py-3 text-sm">
        <div>
          <h3 className="font-semibold leading-snug">{row?.title ?? work.data?.title}</h3>
          <p className="mt-1 text-[var(--muted-foreground)]">
            {[
              work.data?.year ?? row?.year,
              work.data?.venue ?? row?.venue,
              work.data?.type ?? row?.type,
            ]
              .filter(Boolean)
              .join(" · ")}
          </p>
          <div className="mt-1 flex flex-wrap items-center gap-1">
            {row && <Badge variant="secondary">{stateLabel[row.state]}</Badge>}
            {(work.data?.is_retracted ?? row?.is_retracted) === true && (
              <Badge variant="destructive">{t("details.retracted")}</Badge>
            )}
            {work.data?.doi && (
              <Link
                href={`https://doi.org/${work.data.doi}`}
                className="text-xs underline underline-offset-2"
              >
                {t("details.linkDoi")}
              </Link>
            )}
            {work.data?.openalex_id && (
              <Link
                href={`https://openalex.org/${work.data.openalex_id}`}
                className="text-xs underline underline-offset-2"
              >
                {t("details.linkOpenAlex")}
              </Link>
            )}
            {work.data?.pmid && (
              <Link
                href={`https://pubmed.ncbi.nlm.nih.gov/${work.data.pmid}/`}
                className="text-xs underline underline-offset-2"
              >
                {t("details.linkPubMed")}
              </Link>
            )}
          </div>
          {authors.length > 0 && (
            <p className="mt-1 text-[var(--muted-foreground)]">{authors.join(", ")}</p>
          )}
        </div>

        {row && <ScoreBlock row={row} allRows={data?.results ?? []} />}

        {row && row.reasons.length > 0 && (
          <section aria-label={t("details.why")}>
            <h3 className="font-medium">{t("details.why")}</h3>
            <ul className="mt-1 space-y-1">
              {row.reasons.map((reason, index) => (
                <li
                  key={`${reason.kind}-${index}`}
                  className="rounded-[var(--radius)] bg-[var(--muted)]/60 px-2 py-1.5 text-xs"
                >
                  {reasonText(reason, tReasons)}
                </li>
              ))}
            </ul>
          </section>
        )}

        {row && (
          <section aria-label={t("details.foundTitle")}>
            <h3 className="font-medium">{t("details.foundTitle")}</h3>
            {row.via.length === 0 ? (
              <p className="mt-1 text-xs text-[var(--muted-foreground)]">
                {row.state === "core" ? t("details.isSeed") : t("details.foundEmpty")}
              </p>
            ) : (
              <ul className="mt-1 space-y-1 text-xs">
                {row.via.map((via, index) => (
                  <li key={`${via.method}-${via.from_work_id ?? "x"}-${index}`}>
                    {t(`details.found${via.method.charAt(0).toUpperCase()}${via.method.slice(1)}`)}
                    {via.from_work_id != null && (
                      <>
                        {" "}
                        <button
                          type="button"
                          onClick={() => focus(via.from_work_id ?? null)}
                          className="text-left underline underline-offset-2 hover:text-[var(--primary-text)]"
                        >
                          &ldquo;
                          {byId.get(via.from_work_id)?.title ?? t("details.unknownPaper")}&rdquo;
                        </button>
                      </>
                    )}
                    {via.rank != null && (
                      <span className="text-[var(--muted-foreground)]">
                        {" "}
                        · {t("details.foundRank", { rank: via.rank })}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}

        <section aria-label={t("details.recordTitle")}>
          <h3 className="font-medium">{t("details.recordTitle")}</h3>
          {work.isPending && <p className="mt-1 text-[var(--muted-foreground)]">…</p>}
          {work.isError && (
            <p className="mt-1 text-[var(--destructive)]">
              {work.error instanceof Error && work.error.message.includes("404")
                ? t("details.notInProject")
                : t("details.loadError")}
            </p>
          )}
          {work.data && (
            <div className="mt-1 space-y-2">
              {work.data.abstract && (
                <p className="leading-relaxed text-[var(--muted-foreground)]">
                  {work.data.abstract}
                </p>
              )}
              {citations.length > 0 && (
                <p className="text-xs text-[var(--muted-foreground)]">
                  {t("details.citations")}: {citations.join(", ")}
                </p>
              )}
              {(work.data.topics ?? []).length > 0 && (
                <div className="flex flex-wrap gap-1">
                  {(work.data.topics ?? [])
                    .map(topicChip)
                    .filter(Boolean)
                    .map((chip) => (
                      <span
                        key={chip}
                        className="rounded-md border border-[var(--border)] bg-[var(--muted)] px-2 py-0.5 text-[11px]"
                      >
                        {chip}
                      </span>
                    ))}
                </div>
              )}
            </div>
          )}
        </section>
      </div>
      {row && (
        <div className="shrink-0 space-y-1.5 border-t border-[var(--border)] px-3 py-2">
          <div className="flex flex-wrap gap-1.5">
            {row.state !== "core" && (
              <Button
                variant="outline"
                size="sm"
                disabled={setState.isPending}
                onClick={() => setState.mutate({ workIds: [workId], state: "core" })}
              >
                {t("details.useAsSeed")}
              </Button>
            )}
            {row.state !== "included" && (
              <Button
                variant="outline"
                size="sm"
                disabled={setState.isPending}
                onClick={() => setState.mutate({ workIds: [workId], state: "included" })}
              >
                {t("details.keep")}
              </Button>
            )}
            {row.state !== "excluded" && (
              <Button
                variant="outline"
                size="sm"
                disabled={setState.isPending}
                onClick={() => setState.mutate({ workIds: [workId], state: "excluded" })}
              >
                {t("details.exclude")}
              </Button>
            )}
          </div>
          <div className="flex flex-wrap gap-1.5">
            <Button
              variant="outline"
              size="sm"
              disabled={expand.isPending}
              onClick={() => expand.mutate({ workIds: [workId], direction: "citing" })}
            >
              {t("details.expandCiting")}
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={expand.isPending}
              onClick={() => expand.mutate({ workIds: [workId], direction: "references" })}
            >
              {t("details.expandReferences")}
            </Button>
          </div>
          <StartError error={expand.error} />
        </div>
      )}
    </aside>
  );
}

/** Score bar, every signal with a bar, and the plain-words expander. */
function ScoreBlock({ row, allRows }: { row: ResultRow; allRows: ResultRow[] }) {
  const t = useTranslations("mapperWorkspace");
  // Bars are relative to the best value in the current list; ranks
  // invert (rank 1 is the best and shows a full bar).
  const max = React.useMemo(() => {
    const out = {
      cites_seeds: 0,
      cited_by_seeds: 0,
      cocitation: 0,
      coupling: 0,
      cited_in_list: 0,
      keyword: 0,
      semantic: 0,
    };
    for (const r of allRows) {
      const s = r.signals;
      out.cites_seeds = Math.max(out.cites_seeds, s.cites_seeds);
      out.cited_by_seeds = Math.max(out.cited_by_seeds, s.cited_by_seeds);
      out.cocitation = Math.max(out.cocitation, s.cocitation);
      out.coupling = Math.max(out.coupling, s.coupling);
      out.cited_in_list = Math.max(out.cited_in_list, s.cited_in_list);
      if (s.keyword_rank !== null && (out.keyword === 0 || s.keyword_rank < out.keyword))
        out.keyword = s.keyword_rank;
      if (s.semantic_rank !== null && (out.semantic === 0 || s.semantic_rank < out.semantic))
        out.semantic = s.semantic_rank;
    }
    return out;
  }, [allRows]);

  const rows = signalRows(row.signals, max);

  return (
    <section aria-label={t("details.score")}>
      <div className="flex items-center gap-2">
        <div aria-hidden className="h-2 w-32 overflow-hidden rounded-full bg-[var(--muted)]">
          <div
            className="h-full rounded-full bg-[var(--primary)]"
            style={{ width: `${Math.max(1, Math.round(row.score))}%` }}
          />
        </div>
        <span className="text-xs font-semibold tabular-nums">
          {t("details.score")}: {Math.round(row.score)}
        </span>
      </div>
      <table className="mt-2 w-full text-xs">
        <caption className="sr-only">{t("details.signals")}</caption>
        <tbody>
          {rows.map(([key, label, value, bar]) => (
            <tr key={key} className="border-t border-[var(--border)]">
              <th
                scope="row"
                className="py-1 pr-2 text-left font-normal text-[var(--muted-foreground)]"
              >
                {t(label)}
              </th>
              <td className="py-1 pr-2 tabular-nums">{value}</td>
              <td className="w-24 py-1">
                <div aria-hidden className="h-1.5 overflow-hidden rounded-full bg-[var(--muted)]">
                  <div
                    className="h-full rounded-full bg-[var(--primary)]"
                    style={{ width: `${bar}%` }}
                  />
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <details className="mt-2">
        <summary className="cursor-pointer text-xs font-medium">{t("details.howScored")}</summary>
        <p className="mt-1 text-xs leading-relaxed text-[var(--muted-foreground)]">
          {t("details.howScoredText")}
        </p>
      </details>
    </section>
  );
}

/** One row per signal: key, message key, display value, bar percentage.
 * Bars are relative to the best value in the list; a missing signal
 * keeps its row out. */
function signalRows(
  s: ResultSignals,
  max: {
    cites_seeds: number;
    cited_by_seeds: number;
    cocitation: number;
    coupling: number;
    cited_in_list: number;
    keyword: number;
    semantic: number;
  },
): [string, string, string, number][] {
  const clamp = (pct: number) => Math.max(2, Math.min(100, pct));
  const rel = (value: number, best: number) =>
    best > 0 ? clamp(Math.round((value / best) * 100)) : 2;
  const rankBar = (rank: number, best: number) =>
    best > 0 ? clamp(Math.round((best / rank) * 100)) : 2;
  const out: [string, string, string, number][] = [];
  if (s.keyword_rank !== null)
    out.push([
      "keyword_rank",
      "signal.keyword_rank",
      String(s.keyword_rank),
      rankBar(s.keyword_rank, max.keyword),
    ]);
  if (s.semantic_rank !== null)
    out.push([
      "semantic_rank",
      "signal.semantic_rank",
      String(s.semantic_rank),
      rankBar(s.semantic_rank, max.semantic),
    ]);
  out.push([
    "cites_seeds",
    "signal.cites_seeds",
    String(s.cites_seeds),
    rel(s.cites_seeds, max.cites_seeds),
  ]);
  out.push([
    "cited_by_seeds",
    "signal.cited_by_seeds",
    String(s.cited_by_seeds),
    rel(s.cited_by_seeds, max.cited_by_seeds),
  ]);
  out.push([
    "cocitation",
    "signal.cocitation",
    s.cocitation.toFixed(2),
    rel(s.cocitation, max.cocitation),
  ]);
  out.push(["coupling", "signal.coupling", s.coupling.toFixed(2), rel(s.coupling, max.coupling)]);
  if (s.similarity !== null)
    out.push([
      "similarity",
      "signal.similarity",
      `${Math.round(s.similarity * 100)}%`,
      clamp(Math.round(s.similarity * 100)),
    ]);
  out.push([
    "cited_in_list",
    "signal.cited_in_list",
    String(s.cited_in_list),
    rel(s.cited_in_list, max.cited_in_list),
  ]);
  out.push([
    "excluded_share",
    "signal.excluded_share",
    `${Math.round(s.excluded_share * 100)}%`,
    clamp(Math.round(s.excluded_share * 100)),
  ]);
  return out;
}
