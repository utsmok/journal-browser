"use client";

import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { CountsOut } from "@/lib/mapper/query-api";

/** Counts result: per-block and per-term hit counts with unique
yields, the year histogram, the missed-core panel with one-click
repair terms, and refinement warnings. */
export function QueryCounts({
  counts,
  labels,
  disabled,
  onDisableBlock,
  onAddTerm,
}: {
  counts: CountsOut;
  labels: Record<string, string>;
  disabled?: boolean;
  onDisableBlock: (blockId: string) => void;
  onAddTerm: (text: string, blockId: string, mesh?: string) => void;
}) {
  const [target, setTarget] = useState<Record<string, string>>({});
  const missed = counts.core.missed;
  const years = counts.years.slice(0, 12);
  const maxYear = Math.max(1, ...years.map((y) => y.count));
  const blocks = counts.per_block.map((row) => row.id);

  return (
    <div className="space-y-4 text-sm">
      <div className="flex flex-wrap items-baseline gap-2">
        <span className="text-lg font-semibold tabular-nums">{counts.total.toLocaleString()}</span>
        <span className="text-[var(--muted-foreground)]">works in scope</span>
        {counts.n_terms > 0 && (
          <span className="text-xs text-[var(--muted-foreground)]">
            {counts.n_terms} terms in {counts.n_blocks} blocks
          </span>
        )}
      </div>

      {counts.warnings.map((warning) => (
        <p
          key={warning}
          className="rounded-[var(--radius)] border border-[var(--border)] px-3 py-2 text-[var(--muted-foreground)]"
        >
          {warning}
        </p>
      ))}

      <ul className="space-y-1">
        {counts.per_block.map((block) => (
          <li key={block.id} className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{labels[block.id] || block.id}</span>
            <span className="tabular-nums text-[var(--muted-foreground)]">
              {block.count.toLocaleString()} hits
            </span>
            {block.core > 0 ? (
              <Badge variant="outline">{block.core} core</Badge>
            ) : (
              <span className="text-xs text-[var(--muted-foreground)]">no core papers</span>
            )}
            {block.expand > 0 && (
              <span className="text-xs tabular-nums text-[var(--muted-foreground)]">
                turning it off adds {block.expand.toLocaleString()}
              </span>
            )}
            {block.refine && (
              <button
                type="button"
                className="text-xs text-[var(--destructive)] underline"
                onClick={() => onDisableBlock(block.id)}
              >
                Turn off block
              </button>
            )}
          </li>
        ))}
      </ul>

      {years.length > 0 && (
        <div>
          <h4 className="font-medium">Works per year</h4>
          <ul className="mt-1 space-y-0.5">
            {years.map((row) => (
              <li key={row.year ?? "unknown"} className="flex items-center gap-2">
                <span className="w-12 text-right tabular-nums text-xs text-[var(--muted-foreground)]">
                  {row.year ?? "?"}
                </span>
                <span
                  className="h-2 rounded-[var(--radius)] bg-[var(--brand)]"
                  style={{ width: `${Math.max(2, (row.count / maxYear) * 160)}px` }}
                />
                <span className="tabular-nums text-xs">{row.count.toLocaleString()}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div>
        <h4 className="font-medium">Core coverage</h4>
        {missed.length === 0 ? (
          <p className="mt-1 text-[var(--muted-foreground)]">
            Every core paper matches at least one block.
          </p>
        ) : (
          <ul className="mt-1 space-y-2">
            {missed.map((row) => (
              <li key={row.work_id} className="text-[var(--muted-foreground)]">
                <span className="text-[var(--foreground)]">{row.title || "Untitled"}</span>
                {row.year ? <span> ({row.year})</span> : null}
                {": no block matches; the paper mentions "}
                {row.present_terms.length > 0 ? (
                  <span>{row.present_terms.length} query term(s) from other blocks</span>
                ) : (
                  <span>none of the query terms</span>
                )}
                {row.candidates.length > 0 && (
                  <ul className="mt-1 space-y-1">
                    {row.candidates.map((candidate) => (
                      <li key={candidate.text} className="flex flex-wrap items-center gap-2">
                        <span className="text-[var(--foreground)]">{candidate.text}</span>
                        <span className="text-xs tabular-nums">
                          in {candidate.works} of your papers
                          {candidate.source !== "term" ? ` (${candidate.source})` : ""}
                        </span>
                        <select
                          value={target[candidate.text] ?? blocks[0] ?? ""}
                          onChange={(e) =>
                            setTarget({ ...target, [candidate.text]: e.target.value })
                          }
                          className="h-8 rounded-[var(--radius)] border border-[var(--border)] bg-transparent px-2 text-xs"
                          aria-label={`Block for ${candidate.text}`}
                        >
                          {blocks.map((id) => (
                            <option key={id} value={id}>
                              {labels[id] || id}
                            </option>
                          ))}
                        </select>
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={disabled || blocks.length === 0}
                          onClick={() =>
                            onAddTerm(
                              candidate.text,
                              target[candidate.text] ?? blocks[0],
                              candidate.mesh ?? undefined,
                            )
                          }
                        >
                          Add
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
