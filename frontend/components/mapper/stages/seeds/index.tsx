"use client";

/**
 * Seeds stage: paste ids or a RIS/BibTeX file, confirm title matches,
 * and manage the core list. Ids go to POST /seeds/import (lists above
 * 25 answer with a job, watched through useJob); file entries without
 * ids go to POST /seeds/match and wait for a confirm click.
 */
import * as React from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { InfoTip } from "@/components/ui/hint";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useProject } from "@/components/mapper/workspace/project-context";
import { ApiError, mapperGet, mapperPatch, mapperPost, mapperPut } from "@/lib/mapper/api";
import { missingSources } from "@/lib/mapper/holdings";
import { chunk, splitCitationEntries, splitSeedIds } from "@/lib/mapper/seeds-parse";
import { useJob } from "@/lib/mapper/use-job";
import type { components } from "@/lib/api-types";

type SeedImportOut = components["schemas"]["SeedImportOut"];
type SeedImportJob = components["schemas"]["SeedImportJob"];
type ReferenceMatchRow = components["schemas"]["ReferenceMatchRow"];
type PureSearchOut = components["schemas"]["PureSearchOut"];
type ProjectState = components["schemas"]["PaperOut"]["state"];

function errorText(err: unknown, fallback: string): string {
  return err instanceof ApiError && err.status === 402
    ? "The server OpenAlex budget is used up for today; add your own key."
    : fallback;
}

export default function Stage() {
  const { project, papers, select } = useProject();
  const projectId = project.id;
  const queryClient = useQueryClient();

  const [paste, setPaste] = React.useState("");
  const [busy, setBusy] = React.useState<"import" | "file" | null>(null);
  const [report, setReport] = React.useState<SeedImportOut | null>(null);
  const [importJobId, setImportJobId] = React.useState<string | null>(null);
  const [confirmRows, setConfirmRows] = React.useState<ReferenceMatchRow[] | null>(null);
  const [noMatch, setNoMatch] = React.useState<string[] | null>(null);
  const [error, setError] = React.useState<string | null>(null);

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
    } else if (status === "failed" || status === "cancelled" || status === "interrupted") {
      setError(importJob.job?.error || "The import did not finish.");
      setImportJobId(null);
    }
  }, [importJob.job, importJobId]);

  const refreshPapers = React.useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["mapper", "project", projectId, "papers"] });
  }, [projectId, queryClient]);

  const importIds = React.useCallback(
    async (ids: string[]) => {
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
        refreshPapers();
      }
    },
    [projectId, refreshPapers],
  );

  const runPasteImport = async () => {
    const ids = splitSeedIds(paste);
    if (ids.length === 0) return;
    setBusy("import");
    try {
      await importIds(ids);
      setPaste("");
    } catch (err) {
      setError(errorText(err, "The import failed."));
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
      // citation-js and its RIS/BibTeX plugins self-register on import;
      // the lazy load keeps the parser (~100 kB) out of the initial
      // mapper bundle, and it is only needed once a file arrives.
      const { Cite } = await import("@citation-js/core");
      await import("@citation-js/plugin-ris");
      await import("@citation-js/plugin-bibtex");
      const cite = await Cite.async(text);
      const { ids, refs } = splitCitationEntries(cite.data);
      if (ids.length > 0) await importIds(ids);
      const confirms: ReferenceMatchRow[] = [];
      const missing: string[] = [];
      for (const part of chunk(refs, 25)) {
        const rows = await mapperPost<ReferenceMatchRow[]>(`/projects/${projectId}/seeds/match`, {
          references: part,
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
    } catch (err) {
      setError(errorText(err, "The file could not be read."));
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
      setError(errorText(err, "The paper could not be imported."));
    }
  };

  const setState = useMutation({
    mutationFn: ({ workId, state }: { workId: number; state: ProjectState }) =>
      mapperPut(`/projects/${projectId}/papers/${workId}`, { state }),
    onSuccess: refreshPapers,
  });

  const corePapers = papers.filter((p) => p.state === "core");
  const pasteIds = splitSeedIds(paste);

  // Pure picker: the institution's own publications, searched by the
  // author name the user types; chosen works import through the same
  // id path as pasted ids.
  const [pureAuthor, setPureAuthor] = React.useState("");
  const [pureRows, setPureRows] = React.useState<PureSearchOut | null>(null);
  const [pureBusy, setPureBusy] = React.useState(false);
  const [pureNote, setPureNote] = React.useState<string | null>(null);
  const [purePicked, setPurePicked] = React.useState<Set<string>>(new Set());

  const searchPure = async () => {
    setPureBusy(true);
    setPureNote(null);
    setPurePicked(new Set());
    try {
      const out = await mapperGet<PureSearchOut>(`/projects/${projectId}/seeds/pure`, {
        author: pureAuthor.trim(),
      });
      setPureRows(out);
      if (!out.institution) {
        setPureNote("This project has no institution set, so the Pure search cannot run.");
      }
    } catch (err) {
      setError(errorText(err, "The Pure search failed."));
    } finally {
      setPureBusy(false);
    }
  };

  const importPure = async () => {
    const rows = (pureRows?.rows ?? []).filter((row) => purePicked.has(row.pure_uuid));
    const ids = rows
      .map((row) => row.openalex_id ?? row.doi)
      .filter((id): id is string => Boolean(id));
    setPurePicked(new Set());
    await importIds(ids);
  };

  // The brief saves to the project debounced, like the vocabulary and
  // the query tree. Only edits that differ from the loaded value save.
  const [brief, setBrief] = React.useState(project.brief);
  const briefDirtyRef = React.useRef<string | null>(null);
  React.useEffect(() => {
    if (brief !== project.brief) briefDirtyRef.current = brief;
    const timer = setTimeout(async () => {
      const current = briefDirtyRef.current;
      if (current === null || current === project.brief) return;
      try {
        await mapperPatch(`/projects/${projectId}`, { brief: current });
        if (briefDirtyRef.current === current) briefDirtyRef.current = null;
        void queryClient.invalidateQueries({ queryKey: ["mapper", "project", projectId] });
      } catch {
        // keep the text; the next edit retries the save
      }
    }, 700);
    return () => clearTimeout(timer);
  }, [brief, projectId, project.brief, queryClient]);

  return (
    <div className="mx-auto max-w-3xl space-y-8 p-4">
      <section aria-labelledby="seeds-brief-heading">
        <h2 id="seeds-brief-heading" className="text-base font-semibold">
          Brief
        </h2>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          The research question and scope of this mapping, in one place. Saving is automatic.
        </p>
        <textarea
          aria-labelledby="seeds-brief-heading"
          value={brief}
          onChange={(e) => setBrief(e.target.value)}
          rows={4}
          className="mt-2 w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-2 text-sm"
          placeholder="What question does this mapping answer? What is in and out of scope?"
        />
      </section>

      <section aria-labelledby="seeds-paste-heading">
        <h2 id="seeds-paste-heading" className="text-base font-semibold">
          Add seeds by id
        </h2>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          DOI, PMID, PMCID, arXiv id or OpenAlex id, one or more per line. Examples: 10.1234/abc,
          PMID:12345, arXiv:2101.00001, W123.
        </p>
        <label htmlFor="seeds-paste" className="mt-2 block text-sm font-medium">
          Ids to import
        </label>
        <textarea
          id="seeds-paste"
          value={paste}
          onChange={(e) => setPaste(e.target.value)}
          rows={6}
          className="mt-1 w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-2 font-mono text-sm"
          placeholder={"10.1126/science.abc1234\nPMID:32197585"}
        />
        <div className="mt-2 flex items-center gap-2">
          <Button
            size="sm"
            disabled={pasteIds.length === 0 || busy !== null || importJob.running}
            onClick={() => void runPasteImport()}
          >
            {busy === "import" ? "Importing…" : `Import ${pasteIds.length || ""}`.trimEnd()}
          </Button>
          <span className="text-xs text-[var(--muted-foreground)]">
            Lists over 25 ids run in the background.
          </span>
        </div>
      </section>

      <section aria-labelledby="seeds-file-heading">
        <h2 id="seeds-file-heading" className="text-base font-semibold">
          Import a RIS or BibTeX file
        </h2>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          Entries with a DOI or PMID become seeds at once. Titles without an id are searched, and
          you confirm each match.
          <InfoTip
            label="RIS or BibTeX import"
            content="The file is read in this browser and never leaves it; only the ids and titles are sent to the server."
            className="ml-1 align-middle"
          />
        </p>
        <label htmlFor="seeds-file" className="mt-2 block text-sm font-medium">
          .ris or .bib file
        </label>
        <input
          id="seeds-file"
          type="file"
          accept=".ris,.bib,.txt,text/plain"
          disabled={busy !== null || importJob.running}
          onChange={(e) => {
            void onFile(e.target.files?.[0]);
            e.target.value = "";
          }}
          className="mt-1 block text-sm"
        />
        {busy === "file" && <p className="mt-2 text-sm">Reading the file…</p>}
      </section>

      <section aria-labelledby="seeds-pure-heading">
        <h2 id="seeds-pure-heading" className="text-base font-semibold">
          Add your own publications from Pure
        </h2>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          Search the publications your institution registers in Pure by author name, and add the
          ones that are yours.
          <InfoTip
            label="Pure search"
            content="The search runs over the works your institution already harvested into this tool; it makes no API call until you import."
            className="ml-1 align-middle"
          />
        </p>
        <label htmlFor="seeds-pure-author" className="mt-2 block text-sm font-medium">
          Author name
        </label>
        <div className="mt-1 flex gap-2">
          <input
            id="seeds-pure-author"
            type="text"
            value={pureAuthor}
            onChange={(e) => setPureAuthor(e.target.value)}
            className="w-full max-w-xs rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1 text-sm"
            placeholder="Family name, or first and family name"
          />
          <Button
            size="sm"
            disabled={pureAuthor.trim().length < 2 || pureBusy}
            onClick={() => void searchPure()}
          >
            {pureBusy ? "Searching…" : "Search Pure"}
          </Button>
        </div>
        {pureNote && (
          <p role="note" className="mt-2 text-sm text-[var(--muted-foreground)]">
            {pureNote}
          </p>
        )}
        {pureRows && pureRows.institution && pureRows.rows.length === 0 && (
          <p className="mt-2 text-sm text-[var(--muted-foreground)]">
            No publications of {pureRows.institution} match this author.
          </p>
        )}
        {pureRows && pureRows.rows.length > 0 && (
          <>
            <ul className="mt-3 space-y-1">
              {pureRows.rows.map((row) => {
                const importable = Boolean(row.openalex_id ?? row.doi);
                return (
                  <li key={row.pure_uuid} className="flex items-start gap-2 text-sm">
                    <input
                      id={`pure-${row.pure_uuid}`}
                      type="checkbox"
                      className="mt-1"
                      disabled={!importable}
                      checked={purePicked.has(row.pure_uuid)}
                      onChange={(e) => {
                        setPurePicked((picked) => {
                          const next = new Set(picked);
                          if (e.target.checked) next.add(row.pure_uuid);
                          else next.delete(row.pure_uuid);
                          return next;
                        });
                      }}
                    />
                    <label htmlFor={`pure-${row.pure_uuid}`} className="text-left">
                      {row.title}{" "}
                      <span className="text-[var(--muted-foreground)]">
                        {[row.year, row.author].filter(Boolean).join(" · ")}
                      </span>
                      {!importable && (
                        <span className="ml-1 text-xs text-[var(--muted-foreground)]">
                          no DOI in Pure, cannot import
                        </span>
                      )}
                    </label>
                  </li>
                );
              })}
            </ul>
            <div className="mt-2 flex items-center gap-2">
              <Button
                size="sm"
                disabled={purePicked.size === 0 || busy !== null}
                onClick={() => void importPure()}
              >
                {`Add ${purePicked.size || ""} as core papers`.trimEnd()}
              </Button>
              <span className="text-xs text-[var(--muted-foreground)]">
                Importing asks the sources for the full record of each paper.
              </span>
            </div>
          </>
        )}
      </section>

      {importJob.running && (
        <section
          aria-live="polite"
          className="rounded-[var(--radius)] border border-[var(--border)] p-3 text-sm"
        >
          <p className="font-medium">Import running</p>
          <p className="mt-1 tabular-nums text-[var(--muted-foreground)]">
            {typeof importJob.job?.progress?.imported === "number"
              ? `${importJob.job.progress.imported} imported.`
              : "Resolving ids…"}
          </p>
          <Button
            variant="outline"
            size="sm"
            className="mt-2"
            onClick={() => void importJob.cancel()}
          >
            Cancel import
          </Button>
        </section>
      )}

      {error && (
        <p role="alert" className="text-sm text-[var(--destructive)]">
          {error}
        </p>
      )}

      {report && (
        <section aria-labelledby="seeds-report-heading" className="text-sm">
          <h2 id="seeds-report-heading" className="font-semibold">
            Imported {report.imported.length} {report.imported.length === 1 ? "paper" : "papers"}
          </h2>
          {report.imported.length > 0 && (
            <ul className="mt-1 space-y-0.5">
              {report.imported.map((row) => (
                <li key={row.work_id}>
                  {row.title || row.requested}{" "}
                  <span className="text-xs text-[var(--muted-foreground)]">({row.requested})</span>
                </li>
              ))}
            </ul>
          )}
          {report.unmatched.length > 0 && (
            <p className="mt-2 text-[var(--muted-foreground)]">
              Not found: {report.unmatched.join(", ")}
            </p>
          )}
        </section>
      )}

      {noMatch && noMatch.length > 0 && (
        <section className="text-sm">
          <h3 className="font-semibold">No match found</h3>
          <ul className="mt-1 list-disc pl-5 text-[var(--muted-foreground)]">
            {noMatch.map((title) => (
              <li key={title}>{title}</li>
            ))}
          </ul>
        </section>
      )}

      {confirmRows && confirmRows.length > 0 && (
        <section aria-labelledby="seeds-confirm-heading" className="text-sm">
          <h2 id="seeds-confirm-heading" className="font-semibold">
            Confirm these {confirmRows.length === 1 ? "match" : "matches"}
          </h2>
          <ul className="mt-2 space-y-3">
            {confirmRows.map((row) => {
              const best = row.candidates[0];
              return (
                <li
                  key={row.requested.title}
                  className="rounded-[var(--radius)] border border-[var(--border)] p-3"
                >
                  <p className="font-medium">You asked for: {row.requested.title}</p>
                  {best && (
                    <p className="mt-1">
                      Found: {best.title} {best.year ? `(${best.year})` : ""}{" "}
                      <Badge variant="secondary">{Math.round(best.score * 100)}% match</Badge>{" "}
                      <span className="text-xs text-[var(--muted-foreground)]">
                        via {best.source}
                      </span>
                    </p>
                  )}
                  <div className="mt-2 flex gap-2">
                    <Button size="sm" onClick={() => void confirmMatch(row)}>
                      Add as core paper
                    </Button>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() =>
                        setConfirmRows((rows) => (rows ? rows.filter((r) => r !== row) : null))
                      }
                    >
                      Skip
                    </Button>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <section aria-labelledby="seeds-core-heading">
        <h2 id="seeds-core-heading" className="text-base font-semibold">
          Core papers ({corePapers.length})
        </h2>
        <p className="mt-1 text-sm text-[var(--muted-foreground)]">
          Core papers drive the network ranking, the vocabulary, and the query coverage checks.
          Select a title to see its record.
        </p>
        {corePapers.length === 0 ? (
          <p className="mt-3 text-sm text-[var(--muted-foreground)]">
            No core papers yet. Import ids above, or find papers in the explore stage and mark them
            core there.
          </p>
        ) : (
          <Table className="mt-2">
            <TableHeader>
              <TableRow>
                <TableHead>Title</TableHead>
                <TableHead className="text-right">Year</TableHead>
                <TableHead>In sources</TableHead>
                <TableHead>
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {corePapers.map((paper) => {
                const missing = missingSources(
                  paper.work.sources,
                  project.settings?.europepmc === true,
                );
                return (
                  <TableRow key={paper.work_id}>
                    <TableCell>
                      <button
                        type="button"
                        onClick={() => select({ kind: "paper", id: String(paper.work_id) })}
                        className="text-left hover:text-[var(--primary-text)] hover:underline"
                      >
                        {paper.work.title}
                      </button>
                      {!paper.work.sources.includes("openalex") && (
                        <Badge variant="outline" className="ml-2">
                          Not in OpenAlex
                        </Badge>
                      )}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {paper.work.year ?? "—"}
                    </TableCell>
                    <TableCell className="text-xs text-[var(--muted-foreground)]">
                      {paper.work.sources.length > 0 ? paper.work.sources.join(", ") : "—"}
                      {missing.length > 0 && (
                        <span className="ml-1">not in {missing.join(", ")}</span>
                      )}
                    </TableCell>
                    <TableCell>
                      <div className="flex justify-end gap-2">
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={setState.isPending}
                          onClick={() =>
                            setState.mutate({ workId: paper.work_id, state: "included" })
                          }
                        >
                          Include
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={setState.isPending}
                          onClick={() =>
                            setState.mutate({ workId: paper.work_id, state: "excluded" })
                          }
                        >
                          Exclude
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}
      </section>
    </div>
  );
}
