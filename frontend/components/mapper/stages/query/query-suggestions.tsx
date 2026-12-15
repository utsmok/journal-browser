"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import type { SuggestionsOut } from "@/lib/mapper/query-api";
import type { QueryTree } from "@/lib/mapper/query-tree";

/** Revision suggestions: RM3-lite terms from the query's top results,
and terms that occur mostly in excluded papers (offered for the NOT
block). Accepting a term edits the tree. */
export function QuerySuggestions({
  suggestions,
  tree,
  disabled,
  onAddToBlock,
  onAddNotTerm,
}: {
  suggestions: SuggestionsOut;
  tree: QueryTree;
  disabled?: boolean;
  onAddToBlock: (text: string, blockId: string, mode: "phrase" | "stem") => void;
  onAddNotTerm: (text: string, mode: "phrase" | "stem") => void;
}) {
  const [targets, setTargets] = useState<Record<string, string>>({});
  const blocks = tree.concepts.filter((c) => c.enabled && c.terms.length > 0);
  const empty = suggestions.rm3.length === 0 && suggestions.not_candidates.length === 0;

  return (
    <div className="space-y-4 text-sm">
      <div>
        <h4 className="font-medium">Terms from the top results</h4>
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">
          Frequent words in the current query&apos;s best matches that the query does not cover yet.
        </p>
        {suggestions.rm3.length === 0 ? (
          <p className="mt-1 text-[var(--muted-foreground)]">Nothing new in the top results.</p>
        ) : (
          <ul className="mt-2 space-y-1">
            {suggestions.rm3.map((term) => (
              <li key={term.text} className="flex flex-wrap items-center gap-2">
                <span>{term.text}</span>
                <span className="text-xs tabular-nums text-[var(--muted-foreground)]">
                  in {term.works} results
                </span>
                <select
                  value={targets[term.text] ?? blocks[0]?.id ?? ""}
                  onChange={(e) => setTargets({ ...targets, [term.text]: e.target.value })}
                  className="h-8 rounded-[var(--radius)] border border-[var(--border)] bg-transparent px-2 text-xs"
                  aria-label={`Block for ${term.text}`}
                >
                  {blocks.map((b) => (
                    <option key={b.id} value={b.id}>
                      {b.label || b.id}
                    </option>
                  ))}
                </select>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={disabled || blocks.length === 0}
                  onClick={() =>
                    onAddToBlock(term.text, targets[term.text] ?? blocks[0]?.id, term.mode)
                  }
                >
                  Add
                </Button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {suggestions.not_candidates.length > 0 && (
        <div>
          <h4 className="font-medium">Candidates for the NOT block</h4>
          <p className="mt-1 text-xs text-[var(--muted-foreground)]">
            These words appear mostly in papers you excluded.
          </p>
          <ul className="mt-2 space-y-1">
            {suggestions.not_candidates.map((term) => (
              <li key={term.text} className="flex flex-wrap items-center gap-2">
                <span>{term.text}</span>
                <span className="text-xs tabular-nums text-[var(--muted-foreground)]">
                  in {term.works} excluded papers
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={disabled}
                  onClick={() => onAddNotTerm(term.text, term.mode)}
                >
                  Exclude
                </Button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {empty && suggestions.warnings.length === 0 && (
        <p className="text-[var(--muted-foreground)]">
          Run the harvest first; suggestions need search results.
        </p>
      )}
      {suggestions.warnings.map((warning) => (
        <p key={warning} className="text-[var(--muted-foreground)]">
          {warning}
        </p>
      ))}
    </div>
  );
}
