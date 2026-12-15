"use client";

import * as React from "react";

import { downloadBibtex } from "@/components/mapper/map/downloads";
import type { MapData, PanelState, Paper, Quote } from "@/components/mapper/map/types";
import { quoteKey, type Curation, type ItemCuration } from "@/lib/mapper/curation";
import { EyeOff, Star, Undo2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatInt } from "@/lib/format";

const workHref = (doi: string | null, openalexId: string | null) =>
  doi ? `https://doi.org/${doi}` : openalexId ? `https://openalex.org/${openalexId}` : undefined;

const probeSearchUrl = (query: string) =>
  `https://openalex.org/works?filter=title_and_abstract.search:${encodeURIComponent(query)}`;

const iconBtnClass =
  "flex size-6 cursor-pointer items-center justify-center rounded-full text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]";

/** The closest works per gap probe, the verbatim gap quotes from open full
 * text, and the focused OpenAlex searches behind each probe. Stars and
 * hides persist through the project curation and feed the report. */
export function ClosestWork({
  data,
  papersById,
  onOpen,
  onOpenPaper,
  curation,
  onCuration,
}: {
  data: MapData;
  papersById: Map<string, Paper>;
  onOpen: (state: PanelState) => void;
  onOpenPaper: (paper: Paper) => void;
  curation: Curation;
  onCuration: (next: Curation) => void;
}) {
  const updateItems = (section: "works" | "quotes", key: string, patch: ItemCuration | null) => {
    const items = { ...(curation[section] ?? {}) };
    if (patch === null) delete items[key];
    else items[key] = { ...items[key], ...patch };
    onCuration({ ...curation, [section]: items });
  };
  const workCur = (workId: string) => curation.works?.[workId] ?? {};
  const quoteCur = (q: Quote) => curation.quotes?.[quoteKey(q.url, q.quote)] ?? {};
  const allClosest = React.useMemo(() => data.probes.flatMap((p) => p.closest), [data.probes]);
  const closestById = React.useMemo(() => {
    const byId = new Map(papersById);
    return allClosest.flatMap((c) => {
      const paper = byId.get(c.work_id);
      return paper ? [{ closest: c, paper }] : [];
    });
  }, [allClosest, papersById]);

  if (data.probes.length === 0 && data.quotes.length === 0) {
    return (
      <p className="text-sm text-[var(--muted-foreground)]">
        No gap probes are part of this map specification.
      </p>
    );
  }

  return (
    <div className="space-y-8">
      {data.probes.map((probe) => (
        <div key={probe.id}>
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="max-w-prose">
              <h3 className="text-sm font-semibold">{probe.label}</h3>
              {probe.statement && probe.statement !== probe.label && (
                <p className="mt-1 text-sm text-[var(--muted-foreground)]">{probe.statement}</p>
              )}
            </div>
            <div className="flex items-center gap-2">
              <a
                href={probeSearchUrl(probe.query)}
                target="_blank"
                rel="noreferrer"
                className="text-xs text-[var(--primary-text)] underline-offset-2 hover:underline"
              >
                {formatInt(probe.total)} papers in OpenAlex
              </a>
              <Button
                variant="outline"
                size="sm"
                onClick={() =>
                  onOpen({
                    mode: "papers",
                    title: probe.label,
                    counts: `${formatInt(probe.total)} papers in OpenAlex`,
                    openalexUrl: probeSearchUrl(probe.query),
                    filterHint: { label: probe.label },
                    papers: probe.top.flatMap((id) => {
                      const paper = papersById.get(id);
                      return paper ? [paper] : [];
                    }),
                  })
                }
              >
                Show probe papers
              </Button>
            </div>
          </div>
          {probe.closest.length > 0 ? (
            <div className="overflow-x-auto rounded-[var(--radius)] border border-[var(--border)]">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Closest work</TableHead>
                    <TableHead className="w-16">Year</TableHead>
                    <TableHead className="w-24 text-right">Match score</TableHead>
                    <TableHead className="w-44 text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {probe.closest
                    .filter((c) => !workCur(c.work_id).hidden)
                    .map((c) => {
                      const paper = papersById.get(c.work_id);
                      const href = workHref(c.doi, c.openalex_id);
                      const cur = workCur(c.work_id);
                      return (
                        <TableRow key={c.work_id}>
                          <TableCell>
                            {href ? (
                              <a
                                href={href}
                                target="_blank"
                                rel="noreferrer"
                                className="text-sm font-medium text-[var(--primary-text)] underline-offset-2 hover:underline"
                              >
                                {c.title}
                              </a>
                            ) : (
                              <span className="text-sm font-medium">{c.title}</span>
                            )}
                            {cur.starred && (
                              <Star
                                aria-label="Starred"
                                className="ml-1.5 inline size-3 align-middle text-[var(--primary-text)]"
                                fill="currentColor"
                              />
                            )}
                            {paper?.inst && (
                              <span className="ml-2 inline-block align-middle">
                                <Badge>Home</Badge>
                              </span>
                            )}
                          </TableCell>
                          <TableCell className="tabular-nums text-xs">{c.year ?? "–"}</TableCell>
                          <TableCell className="text-right text-xs tabular-nums">
                            {c.score !== null ? c.score.toFixed(2) : "citation order"}
                          </TableCell>
                          <TableCell>
                            <div className="flex items-center justify-end gap-0.5">
                              {paper && (
                                <Button
                                  variant="outline"
                                  size="sm"
                                  className="h-7 px-2 text-xs"
                                  onClick={() => onOpenPaper(paper)}
                                >
                                  Citation links
                                </Button>
                              )}
                              <button
                                type="button"
                                aria-label={cur.starred ? `Unstar ${c.title}` : `Star ${c.title}`}
                                aria-pressed={cur.starred === true}
                                className={iconBtnClass}
                                onClick={() =>
                                  updateItems("works", c.work_id, { starred: !cur.starred })
                                }
                              >
                                <Star
                                  aria-hidden
                                  className="size-3"
                                  fill={cur.starred ? "currentColor" : "none"}
                                />
                              </button>
                              <button
                                type="button"
                                aria-label={`Hide ${c.title}`}
                                className={iconBtnClass}
                                onClick={() => updateItems("works", c.work_id, { hidden: true })}
                              >
                                <EyeOff aria-hidden className="size-3" />
                              </button>
                            </div>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                </TableBody>
              </Table>
              {(() => {
                const hidden = probe.closest.filter((c) => workCur(c.work_id).hidden);
                if (hidden.length === 0) return null;
                return (
                  <details className="border-t border-[var(--border)] px-3 py-2 text-xs">
                    <summary className="cursor-pointer text-[var(--muted-foreground)]">
                      {formatInt(hidden.length)} hidden {hidden.length === 1 ? "work" : "works"}
                    </summary>
                    <ul className="mt-1 space-y-1">
                      {hidden.map((c) => (
                        <li key={c.work_id} className="flex items-center justify-between gap-2">
                          <span>{c.title}</span>
                          <button
                            type="button"
                            aria-label={`Show ${c.title} again`}
                            className={iconBtnClass}
                            onClick={() => updateItems("works", c.work_id, { hidden: false })}
                          >
                            <Undo2 aria-hidden className="size-3" />
                          </button>
                        </li>
                      ))}
                    </ul>
                  </details>
                );
              })()}
            </div>
          ) : (
            <p className="text-xs text-[var(--muted-foreground)]">
              No stored works for this probe; rerun the harvest.
            </p>
          )}
        </div>
      ))}

      <div>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold">Gap sentences from open full text</h3>
            <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
              Verbatim sentences that name a research gap, taken from the open full text of the
              probe and bench-gap papers. Nothing here is generated.
            </p>
          </div>
          {closestById.length > 0 && (
            <Button
              variant="outline"
              size="sm"
              onClick={() =>
                downloadBibtex(
                  closestById.map(({ paper }) => paper),
                  "map-closest-work.bib",
                )
              }
            >
              Download BibTeX
            </Button>
          )}
        </div>
        {(() => {
          const visibleQuotes = data.quotes.filter((q) => !quoteCur(q).hidden);
          const hiddenQuotes = data.quotes.filter((q) => quoteCur(q).hidden);
          if (visibleQuotes.length === 0 && hiddenQuotes.length === 0) {
            return (
              <p className="text-xs text-[var(--muted-foreground)]">
                No open full text matched the gap cues for this map yet.
              </p>
            );
          }
          return (
            <div className="max-w-prose space-y-4">
              {visibleQuotes.map((q: Quote) => {
                const key = quoteKey(q.url, q.quote);
                const cur = quoteCur(q);
                return (
                  <blockquote key={key} className="border-l-2 border-[var(--border)] pl-4">
                    <p className="text-sm italic leading-relaxed">{q.quote}</p>
                    <footer className="mt-1 flex flex-wrap items-center gap-2 text-xs text-[var(--muted-foreground)]">
                      <span>
                        From{" "}
                        <a
                          href={q.url}
                          target="_blank"
                          rel="noreferrer"
                          className="text-[var(--primary-text)] underline-offset-2 hover:underline"
                        >
                          {q.url}
                        </a>
                      </span>
                      <button
                        type="button"
                        aria-label={cur.starred ? "Unstar quote" : "Star quote"}
                        aria-pressed={cur.starred === true}
                        className={iconBtnClass}
                        onClick={() => updateItems("quotes", key, { starred: !cur.starred })}
                      >
                        <Star
                          aria-hidden
                          className="size-3"
                          fill={cur.starred ? "currentColor" : "none"}
                        />
                      </button>
                      <button
                        type="button"
                        aria-label="Hide quote"
                        className={iconBtnClass}
                        onClick={() => updateItems("quotes", key, { hidden: true })}
                      >
                        <EyeOff aria-hidden className="size-3" />
                      </button>
                    </footer>
                  </blockquote>
                );
              })}
              {hiddenQuotes.length > 0 && (
                <details className="text-xs">
                  <summary className="cursor-pointer text-[var(--muted-foreground)]">
                    {formatInt(hiddenQuotes.length)} hidden{" "}
                    {hiddenQuotes.length === 1 ? "quote" : "quotes"}
                  </summary>
                  <ul className="mt-1 space-y-1">
                    {hiddenQuotes.map((q) => {
                      const key = quoteKey(q.url, q.quote);
                      return (
                        <li key={key} className="flex items-center justify-between gap-2">
                          <span className="truncate">{q.quote}</span>
                          <button
                            type="button"
                            aria-label="Show quote again"
                            className={iconBtnClass}
                            onClick={() => updateItems("quotes", key, { hidden: false })}
                          >
                            <Undo2 aria-hidden className="size-3" />
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </details>
              )}
            </div>
          );
        })()}
      </div>
    </div>
  );
}
