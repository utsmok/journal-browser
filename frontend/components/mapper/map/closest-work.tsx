"use client";

import * as React from "react";

import { downloadBibtex } from "@/components/mapper/map/downloads";
import type { MapData, PanelState, Paper, Quote } from "@/components/mapper/map/types";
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

/** The closest works per gap probe, the verbatim gap quotes from open full
 * text, and the focused OpenAlex searches behind each probe. */
export function ClosestWork({
  data,
  papersById,
  onOpen,
  onOpenPaper,
}: {
  data: MapData;
  papersById: Map<string, Paper>;
  onOpen: (state: PanelState) => void;
  onOpenPaper: (paper: Paper) => void;
}) {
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
                    <TableHead className="w-36 text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {probe.closest.map((c) => {
                    const paper = papersById.get(c.work_id);
                    const href = workHref(c.doi, c.openalex_id);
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
                        <TableCell className="text-right">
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
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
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
        {data.quotes.length > 0 ? (
          <div className="max-w-prose space-y-4">
            {data.quotes.map((q: Quote) => (
              <blockquote
                key={`${q.url}-${q.quote.slice(0, 40)}`}
                className="border-l-2 border-[var(--border)] pl-4"
              >
                <p className="text-sm italic leading-relaxed">{q.quote}</p>
                <footer className="mt-1 text-xs text-[var(--muted-foreground)]">
                  From{" "}
                  <a
                    href={q.url}
                    target="_blank"
                    rel="noreferrer"
                    className="text-[var(--primary-text)] underline-offset-2 hover:underline"
                  >
                    {q.url}
                  </a>
                </footer>
              </blockquote>
            ))}
          </div>
        ) : (
          <p className="text-xs text-[var(--muted-foreground)]">
            No open full text matched the gap cues for this map yet.
          </p>
        )}
      </div>
    </div>
  );
}
