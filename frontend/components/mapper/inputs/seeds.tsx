"use client";

/**
 * Your papers (seeds): one search box with OpenAlex autocomplete, a
 * paste box for DOIs, PubMed ids or references, a RIS/BibTeX file, and
 * the institution's Pure works. Imports go through
 * POST /projects/{pid}/seeds/import; references without ids go through
 * /seeds/match and wait for a confirm click (the old seeds stage flow).
 */
import * as React from "react";
import { X } from "lucide-react";
import { useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";

import { Section } from "@/components/mapper/inputs/section";
import { useInvalidateInputs } from "@/components/mapper/inputs/use-inputs";
import { useProject } from "@/components/mapper/workspace/project-context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ApiError, mapperGet, mapperPost } from "@/lib/mapper/api";
import { chunk, splitCitationEntries, splitPasteEntries } from "@/lib/mapper/seeds-parse";
import { useDebounced } from "@/hooks/use-debounced";
import { useJob } from "@/lib/mapper/use-job";
import { useResultActions } from "@/lib/mapper/result-actions";
import type { AutocompleteWork } from "@/lib/mapper/results";
import type { components } from "@/lib/api-types";

type SeedImportOut = components["schemas"]["SeedImportOut"];
type SeedImportJob = components["schemas"]["SeedImportJob"];
type ReferenceMatchRow = components["schemas"]["ReferenceMatchRow"];
type PureSearchOut = components["schemas"]["PureSearchOut"];
type ReferenceDraft = { title: string; authors?: string[]; year?: number | null };

function errorText(err: unknown, budget: string, fallback: string): string {
  return err instanceof ApiError && err.status === 402 ? budget : fallback;
}

export function SeedsSection() {
  const t = useTranslations("mapperWorkspace");
  const { project, papers } = useProject();
  const projectId = project.id;
  const invalidate = useInvalidateInputs();
  const { setState } = useResultActions(projectId);

  const [busy, setBusy] = React.useState<"import" | "file" | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [report, setReport] = React.useState<SeedImportOut | null>(null);
  const [importJobId, setImportJobId] = React.useState<string | null>(null);
  const [confirmRows, setConfirmRows] = React.useState<ReferenceMatchRow[] | null>(null);
  const [noMatch, setNoMatch] = React.useState<string[] | null>(null);

  const importJob = useJob(projectId, importJobId, { onDone: () => setImportJobId(null) });

  // A finished import job carries the same report shape as the
  // synchronous path; take it before the job id is cleared.
  React.useEffect(() => {
    if (!importJobId) return;
    const status = importJob.job?.status;
    if (status === "done") {
      const result = (importJob.job?.result ?? null) as SeedImportOut | null;
      if (result) setReport(result);
      setImportJobId(null);
      invalidate();
    } else if (status === "failed" || status === "cancelled" || status === "interrupted") {
      setError(importJob.job?.error || t("seeds.importFailed"));
      setImportJobId(null);
    }
  }, [importJob.job, importJobId, invalidate, t]);

  const importIds = React.useCallback(
    async (ids: string[]) => {
      if (ids.length === 0) return;
      setError(null);
      setReport(null);
      const data = await mapperPost<SeedImportOut | SeedImportJob>(
        `/projects/${projectId}/seeds/import`,
        { ids },
      );
      if ("job_id" in data) {
        setImportJobId(data.job_id);
      } else {
        setReport(data);
        invalidate();
      }
    },
    [projectId, invalidate],
  );

  /** Look reference drafts up by title; automatic matches import at
   * once, the rest wait for a confirm click. */
  const matchReferences = async (refs: ReferenceDraft[]) => {
    const confirms: ReferenceMatchRow[] = [];
    const missing: string[] = [];
    for (const part of chunk(refs, 25)) {
      const rows = await mapperPost<ReferenceMatchRow[]>(`/projects/${projectId}/seeds/match`, {
        references: part.map((ref) => ({ title: ref.title, authors: ref.authors ?? [] })),
      });
      for (const row of rows) {
        const best = row.candidates[0];
        if (row.status === "auto" && best) {
          const id = best.openalex_id ?? best.doi;
          if (id) {
            await importIds([id]);
            continue;
          }
        }
        if (row.status === "confirm") confirms.push(row);
        else missing.push(row.requested.title);
      }
    }
    setConfirmRows(confirms.length > 0 ? confirms : null);
    setNoMatch(missing.length > 0 ? missing : null);
  };

  const [paste, setPaste] = React.useState("");
  const runPaste = async () => {
    const { ids, refs } = splitPasteEntries(paste);
    if (ids.length === 0 && refs.length === 0) return;
    setBusy("import");
    try {
      await importIds(ids);
      await matchReferences(refs.map((title) => ({ title })));
      setPaste("");
    } catch (err) {
      setError(errorText(err, t("seeds.budgetError"), t("seeds.importFailed")));
    } finally {
      setBusy(null);
    }
  };

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    setBusy("file");
    setError(null);
    setReport(null);
    setConfirmRows(null);
    setNoMatch(null);
    try {
      const text = await file.text();
      // citation-js (about 100 kB with its RIS and BibTeX plugins) loads
      // here rather than statically: only a file import needs it, and a
      // static import would put the parser in every mapper page load.
      const { Cite } = await import("@citation-js/core");
      await import("@citation-js/plugin-ris");
      await import("@citation-js/plugin-bibtex");
      const cite = await Cite.async(text);
      const { ids, refs } = splitCitationEntries(cite.data);
      if (ids.length > 0) await importIds(ids);
      if (refs.length > 0) await matchReferences(refs);
    } catch (err) {
      setError(errorText(err, t("seeds.budgetError"), t("seeds.fileFailed")));
    } finally {
      setBusy(null);
    }
  };

  const confirmMatch = async (row: ReferenceMatchRow) => {
    const best = row.candidates[0];
    const id = best?.openalex_id ?? best?.doi;
    if (!id) return;
    try {
      await importIds([id]);
      setConfirmRows((rows) => (rows ? rows.filter((r) => r !== row) : null));
    } catch (err) {
      setError(errorText(err, t("seeds.budgetError"), t("seeds.importFailed")));
    }
  };

  const seeds = papers.filter((p) => p.state === "core");
  const keptCount = papers.filter((p) => p.state === "included").length;
  const pasteReady = splitPasteEntries(paste);

  return (
    <Section id="inputs-seeds" title={t("seeds.title")} hint={t("seeds.hint")}>
      <SeedSearch onPick={(id) => importIds([id])} />

      <details className="mt-2">
        <summary className="cursor-pointer text-sm font-medium">{t("seeds.pasteLabel")}</summary>
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("seeds.pasteHint")}</p>
        <textarea
          aria-label={t("seeds.pasteLabel")}
          value={paste}
          onChange={(e) => setPaste(e.target.value)}
          rows={4}
          className="mt-1 w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-2 font-mono text-sm"
          placeholder={"10.1126/science.abc1234\nPMID:32197585"}
        />
        <Button
          size="sm"
          className="mt-2"
          disabled={busy !== null || importJob.running}
          onClick={() => void runPaste()}
        >
          {busy === "import"
            ? t("seeds.importing")
            : `${t("seeds.import")} ${pasteReady.ids.length || ""}`.trimEnd()}
        </Button>
      </details>

      <div className="mt-2">
        <label htmlFor="inputs-seeds-file" className="text-sm font-medium">
          {t("seeds.fileLabel")}
        </label>
        <input
          id="inputs-seeds-file"
          type="file"
          accept=".ris,.bib,.txt,text/plain"
          className="mt-1 block w-full text-sm"
          disabled={busy !== null || importJob.running}
          onChange={(e) => {
            void onFile(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("seeds.fileHint")}</p>
        {busy === "file" && <p className="mt-1 text-sm">{t("seeds.importing")}</p>}
      </div>

      {project.institution_code && <PurePicker projectId={projectId} onImport={importIds} />}

      {importJob.running && (
        <p aria-live="polite" className="mt-2 text-sm text-[var(--muted-foreground)]">
          {t("seeds.importRunning")}:{" "}
          {typeof importJob.job?.progress?.imported === "number"
            ? t("seeds.importProgress", { count: importJob.job.progress.imported })
            : t("seeds.resolving")}
        </p>
      )}

      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--destructive)]">
          {error}
        </p>
      )}

      {report && report.unmatched.length > 0 && (
        <p className="mt-2 text-xs text-[var(--muted-foreground)]">
          {t("seeds.notFound", { list: report.unmatched.join(", ") })}
        </p>
      )}

      {noMatch && noMatch.length > 0 && (
        <div className="mt-2">
          <h3 className="text-sm font-semibold">{t("seeds.noMatchTitle")}</h3>
          <ul className="mt-1 list-disc pl-4 text-xs text-[var(--muted-foreground)]">
            {noMatch.map((title) => (
              <li key={title}>{title}</li>
            ))}
          </ul>
        </div>
      )}

      {confirmRows && confirmRows.length > 0 && (
        <div className="mt-2">
          <h3 className="text-sm font-semibold">
            {t("seeds.confirmTitle", { count: confirmRows.length })}
          </h3>
          <ul className="mt-1 space-y-2">
            {confirmRows.map((row) => {
              const best = row.candidates[0];
              return (
                <li
                  key={row.requested.title}
                  className="rounded-[var(--radius)] border border-[var(--border)] p-2 text-sm"
                >
                  <p className="font-medium">
                    {t("seeds.requested", { title: row.requested.title })}
                  </p>
                  {best && (
                    <p className="mt-1 text-[var(--muted-foreground)]">
                      {t("seeds.found", { title: best.title ?? "", year: best.year ?? "" })}{" "}
                      <Badge variant="secondary">
                        {t("seeds.matchScore", { percent: Math.round(best.score * 100) })}
                      </Badge>
                    </p>
                  )}
                  <div className="mt-1 flex gap-2">
                    <Button size="sm" onClick={() => void confirmMatch(row)}>
                      {t("seeds.confirm")}
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        setConfirmRows((rows) => (rows ? rows.filter((r) => r !== row) : null))
                      }
                    >
                      {t("seeds.skip")}
                    </Button>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      <div className="mt-3">
        <h3 className="text-sm font-semibold">{t("seeds.listTitle", { count: seeds.length })}</h3>
        <p className="text-xs text-[var(--muted-foreground)]">
          {t("seeds.kept", { count: keptCount })}
        </p>
        {seeds.length === 0 ? (
          <p className="mt-1 text-sm text-[var(--muted-foreground)]">{t("seeds.empty")}</p>
        ) : (
          <ul className="mt-1 space-y-1">
            {seeds.map((paper) => (
              <li key={paper.work_id} className="flex items-start gap-1 text-sm">
                <span className="min-w-0 flex-1">
                  {paper.work.title}{" "}
                  {paper.work.year !== null && (
                    <span className="text-xs text-[var(--muted-foreground)]">
                      {paper.work.year}
                    </span>
                  )}
                  {!paper.work.sources.includes("openalex") && (
                    <Badge variant="outline" className="ml-1">
                      {t("seeds.notInOpenAlex")}
                    </Badge>
                  )}
                </span>
                <button
                  type="button"
                  aria-label={t("seeds.remove", { title: paper.work.title })}
                  className="rounded-[var(--radius)] p-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
                  disabled={setState.isPending}
                  onClick={() => {
                    setState.mutate({ workIds: [paper.work_id], state: "candidate" });
                    invalidate();
                  }}
                >
                  <X className="size-3.5" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Section>
  );
}

/** OpenAlex autocomplete search; picking a row imports it as a seed. */
function SeedSearch({ onPick }: { onPick: (openalexId: string) => Promise<void> }) {
  const t = useTranslations("mapperWorkspace");
  const [input, setInput] = React.useState("");
  const [open, setOpen] = React.useState(false);
  const [picking, setPicking] = React.useState(false);
  const debounced = useDebounced(input, 250);
  const rootRef = React.useRef<HTMLDivElement>(null);

  React.useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  const rows = useQuery({
    queryKey: ["mapper", "autocomplete-works", debounced],
    queryFn: ({ signal }) =>
      mapperGet<AutocompleteWork[]>("/autocomplete/works", { q: debounced }, signal),
    enabled: open && debounced.trim().length >= 2,
  });

  const pick = async (row: AutocompleteWork) => {
    setPicking(true);
    try {
      await onPick(row.openalex_id);
      setInput("");
      setOpen(false);
    } finally {
      setPicking(false);
    }
  };

  const show = open && debounced.trim().length >= 2;
  return (
    <div ref={rootRef} className="relative">
      <label htmlFor="inputs-seed-search" className="text-sm font-medium">
        {t("seeds.searchLabel")}
      </label>
      <input
        id="inputs-seed-search"
        type="search"
        role="combobox"
        aria-expanded={show}
        aria-controls="inputs-seed-search-list"
        aria-autocomplete="list"
        value={input}
        onChange={(e) => {
          setInput(e.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        placeholder={t("seeds.searchPlaceholder")}
        className="mt-1 w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1.5 text-sm"
      />
      {show && (
        <ul
          id="inputs-seed-search-list"
          role="listbox"
          aria-label={t("seeds.searchLabel")}
          className="absolute inset-x-0 top-full z-10 max-h-64 overflow-y-auto rounded-b-[var(--radius)] border border-t-0 border-[var(--border)] bg-[var(--card)] shadow-sm"
        >
          {rows.isFetching && (
            <li className="px-2 py-1.5 text-sm text-[var(--muted-foreground)]">
              {t("seeds.searching")}
            </li>
          )}
          {!rows.isFetching && (rows.data?.length ?? 0) === 0 && (
            <li className="px-2 py-1.5 text-sm text-[var(--muted-foreground)]">
              {t("seeds.noResults")}
            </li>
          )}
          {(rows.data ?? []).map((row) => (
            <li key={row.openalex_id} role="option" aria-selected={false}>
              <button
                type="button"
                disabled={picking}
                onClick={() => void pick(row)}
                className="w-full px-2 py-1.5 text-left text-sm hover:bg-[var(--muted)]"
              >
                <span className="block truncate font-medium">{row.title}</span>
                <span className="block truncate text-xs text-[var(--muted-foreground)]">
                  {[
                    row.hint ?? null,
                    row.cited_by_count != null
                      ? t("seeds.citedBy", { count: row.cited_by_count })
                      : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** The institution's Pure works, searched by author name; chosen works
 * import through the same id path as pasted ids. */
function PurePicker({
  projectId,
  onImport,
}: {
  projectId: string;
  onImport: (ids: string[]) => Promise<void>;
}) {
  const t = useTranslations("mapperWorkspace");
  const [author, setAuthor] = React.useState("");
  const [rows, setRows] = React.useState<PureSearchOut | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [picked, setPicked] = React.useState<Set<string>>(new Set());
  const [error, setError] = React.useState<string | null>(null);

  const search = async () => {
    setBusy(true);
    setPicked(new Set());
    try {
      setRows(
        await mapperGet<PureSearchOut>(`/projects/${projectId}/seeds/pure`, {
          author: author.trim(),
        }),
      );
    } finally {
      setBusy(false);
    }
  };

  const importPicked = async () => {
    const chosen = (rows?.rows ?? []).filter((row) => picked.has(row.pure_uuid));
    setPicked(new Set());
    const ids = chosen
      .map((row) => row.openalex_id ?? row.doi)
      .filter((id): id is string => Boolean(id));
    setError(null);
    try {
      await onImport(ids);
    } catch {
      setError(t("seeds.importFailed"));
    }
  };

  return (
    <div className="mt-2">
      <label htmlFor="inputs-seeds-pure-author" className="text-sm font-medium">
        {t("seeds.pureLabel")}
      </label>
      <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">{t("seeds.pureHint")}</p>
      <div className="mt-1 flex gap-2">
        <input
          id="inputs-seeds-pure-author"
          type="text"
          value={author}
          onChange={(e) => setAuthor(e.target.value)}
          placeholder={t("seeds.pureAuthor")}
          className="w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1.5 text-sm"
        />
        <Button size="sm" disabled={author.trim().length < 2 || busy} onClick={() => void search()}>
          {busy ? t("seeds.pureSearching") : t("seeds.pureSearch")}
        </Button>
      </div>
      {rows && !rows.institution && (
        <p role="note" className="mt-1 text-xs text-[var(--muted-foreground)]">
          {t("seeds.pureNoInstitution")}
        </p>
      )}
      {rows && rows.institution && rows.rows.length === 0 && (
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">
          {t("seeds.pureNone", { institution: rows.institution })}
        </p>
      )}
      {rows && rows.rows.length > 0 && (
        <>
          <ul className="mt-2 space-y-1">
            {rows.rows.map((row) => {
              const importable = Boolean(row.openalex_id ?? row.doi);
              return (
                <li key={row.pure_uuid} className="flex items-start gap-2 text-sm">
                  <input
                    id={`inputs-pure-${row.pure_uuid}`}
                    type="checkbox"
                    className="mt-1"
                    disabled={!importable}
                    checked={picked.has(row.pure_uuid)}
                    onChange={(e) => {
                      setPicked((prev) => {
                        const next = new Set(prev);
                        if (e.target.checked) next.add(row.pure_uuid);
                        else next.delete(row.pure_uuid);
                        return next;
                      });
                    }}
                  />
                  <label htmlFor={`inputs-pure-${row.pure_uuid}`}>
                    {row.title}{" "}
                    <span className="text-xs text-[var(--muted-foreground)]">
                      {[row.year, row.author].filter(Boolean).join(" · ")}
                    </span>
                    {!importable && (
                      <span className="ml-1 text-xs text-[var(--muted-foreground)]">
                        {t("seeds.pureNoId")}
                      </span>
                    )}
                  </label>
                </li>
              );
            })}
          </ul>
          <Button
            size="sm"
            className="mt-2"
            disabled={picked.size === 0 || busy}
            onClick={() => void importPicked()}
          >
            {t("seeds.pureAdd", { count: picked.size })}
          </Button>
        </>
      )}
      {error && (
        <p role="alert" className="mt-1 text-sm text-[var(--destructive)]">
          {error}
        </p>
      )}
    </div>
  );
}
