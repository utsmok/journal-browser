"use client";

import { Badge } from "@/components/ui/badge";
import type { CountsOut } from "@/lib/mapper/query-api";

/** Counts result: per-block and per-term hit counts, the year
histogram, the missed-core panel, and refinement warnings. */
export function QueryCounts({
  counts,
  labels,
  onDisableBlock,
}: {
  counts: CountsOut;
  labels: Record<string, string>;
  onDisableBlock: (blockId: string) => void;
}) {
  const missed = counts.core.missed;
  const years = counts.years.slice(0, 12);
  const maxYear = Math.max(1, ...years.map((y) => y.count));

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
          <ul className="mt-1 space-y-1">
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
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
