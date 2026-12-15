"use client";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { BlockCount, TermCount } from "@/lib/mapper/query-api";
import {
  TERM_FIELDS,
  newConcept,
  newTerm,
  updateTerm,
  type QueryConcept,
  type QueryTerm,
  type QueryTree,
  type TermField,
  type TermMode,
} from "@/lib/mapper/query-tree";

/** The tree editor: concept blocks (OR inside, AND between), a NOT
block, and per-term field and mode choices. Fully controlled; all
changes flow up through onChange. */
export function QueryEditor({
  tree,
  counts,
  termCounts,
  disabled,
  onChange,
}: {
  tree: QueryTree;
  counts: Map<string, BlockCount>;
  termCounts: Map<string, TermCount>;
  disabled?: boolean;
  onChange: (tree: QueryTree) => void;
}) {
  const hasBlocks = tree.concepts.some((c) => c.terms.length > 0);

  return (
    <div className="space-y-4">
      {tree.concepts.map((concept, index) => (
        <ConceptBlock
          key={concept.id}
          concept={concept}
          index={index}
          counts={counts}
          termCounts={termCounts}
          disabled={disabled}
          onChange={(next) =>
            onChange({
              ...tree,
              concepts: tree.concepts.map((c) => (c.id === concept.id ? next : c)),
            })
          }
          onRemove={() =>
            onChange({ ...tree, concepts: tree.concepts.filter((c) => c.id !== concept.id) })
          }
        />
      ))}

      <div className="flex items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          disabled={disabled}
          onClick={() => onChange({ ...tree, concepts: [...tree.concepts, newConcept()] })}
        >
          Add concept block
        </Button>
        <span className="text-xs text-[var(--muted-foreground)]">
          Blocks are combined with AND, terms within a block with OR.
        </span>
      </div>

      <NotBlock
        tree={tree}
        disabled={disabled}
        onAdd={(term) => onChange({ ...tree, not: { terms: [...tree.not.terms, term] } })}
        onTermChange={(termId, next) => onChange(updateTerm(tree, termId, next))}
        onRemove={(termId) =>
          onChange({ ...tree, not: { terms: tree.not.terms.filter((t) => t.id !== termId) } })
        }
      />

      {!hasBlocks && (
        <p className="text-sm text-[var(--muted-foreground)]">
          Add a concept block with at least one term to build the query.
        </p>
      )}
    </div>
  );
}

function ConceptBlock({
  concept,
  index,
  counts,
  termCounts,
  disabled,
  onChange,
  onRemove,
}: {
  concept: QueryConcept;
  index: number;
  counts: Map<string, BlockCount>;
  termCounts: Map<string, TermCount>;
  disabled?: boolean;
  onChange: (concept: QueryConcept) => void;
  onRemove: () => void;
}) {
  const count = counts.get(concept.id);
  return (
    <section
      className={`rounded-[var(--radius)] border border-[var(--border)] p-3 ${concept.enabled ? "" : "opacity-60"}`}
    >
      <div className="flex items-center gap-2">
        <Input
          value={concept.label}
          placeholder={`Concept ${index + 1} name`}
          disabled={disabled || !concept.enabled}
          onChange={(e) => onChange({ ...concept, label: e.target.value })}
          className="h-8 max-w-56"
          aria-label="Concept name"
        />
        {count && count.count > 0 && (
          <Badge variant={count.refine ? "destructive" : "secondary"}>
            {count.count.toLocaleString()} hits
          </Badge>
        )}
        {count && count.core > 0 && <Badge variant="outline">{count.core} core</Badge>}
        {count && count.expand > 0 && (
          <span className="text-xs tabular-nums text-[var(--muted-foreground)]">
            off adds {count.expand.toLocaleString()}
          </span>
        )}
        {concept.grounding && (
          <label className="flex items-center gap-1 text-xs text-[var(--muted-foreground)]">
            <input
              type="checkbox"
              checked={concept.groundingFilter ?? false}
              disabled={disabled || !concept.enabled}
              onChange={(e) => onChange({ ...concept, groundingFilter: e.target.checked })}
            />
            grounding as filter
          </label>
        )}
        <label className="ml-auto flex items-center gap-1 text-xs text-[var(--muted-foreground)]">
          <input
            type="checkbox"
            checked={concept.enabled}
            disabled={disabled}
            onChange={(e) => onChange({ ...concept, enabled: e.target.checked })}
          />
          in query
        </label>
        <Button
          variant="ghost"
          size="sm"
          disabled={disabled}
          onClick={onRemove}
          aria-label="Remove concept block"
        >
          Remove
        </Button>
      </div>
      {concept.enabled && count?.refine && (
        <p className="mt-2 text-sm text-[var(--destructive)]">
          Many hits and no core papers. Consider turning this block off.
        </p>
      )}
      <ul className="mt-2 space-y-1.5">
        {concept.terms.map((term) => (
          <li key={term.id} className="flex flex-wrap items-center gap-2">
            <TermRow
              term={term}
              count={termCounts.get(term.id)}
              disabled={disabled}
              onChange={(next) =>
                onChange({
                  ...concept,
                  terms: concept.terms.map((t) => (t.id === term.id ? next : t)),
                })
              }
              onRemove={() =>
                onChange({ ...concept, terms: concept.terms.filter((t) => t.id !== term.id) })
              }
            />
          </li>
        ))}
      </ul>
      <div className="mt-2">
        <Button
          variant="ghost"
          size="sm"
          disabled={disabled}
          onClick={() => onChange({ ...concept, terms: [...concept.terms, newTerm()] })}
        >
          Add term
        </Button>
      </div>
    </section>
  );
}

export function TermRow({
  term,
  count,
  disabled,
  onChange,
  onRemove,
}: {
  term: QueryTerm;
  count?: TermCount;
  disabled?: boolean;
  onChange: (term: QueryTerm) => void;
  onRemove: () => void;
}) {
  return (
    <>
      <input
        type="checkbox"
        checked={term.enabled}
        disabled={disabled}
        onChange={(e) => onChange({ ...term, enabled: e.target.checked })}
        aria-label="Term is in the query"
      />
      <Input
        value={term.text}
        placeholder="Search term"
        disabled={disabled || !term.enabled}
        onChange={(e) => onChange({ ...term, text: e.target.value })}
        className="h-8 max-w-xs flex-1"
        aria-label="Search term"
      />
      <select
        value={term.field}
        disabled={disabled || !term.enabled}
        onChange={(e) => onChange({ ...term, field: e.target.value as TermField })}
        className="h-8 rounded-[var(--radius)] border border-[var(--border)] bg-transparent px-2 text-sm"
        aria-label="Field"
      >
        {TERM_FIELDS.map((f) => (
          <option key={f.value} value={f.value}>
            {f.label}
          </option>
        ))}
      </select>
      <select
        value={term.mode}
        disabled={disabled || !term.enabled}
        onChange={(e) => onChange({ ...term, mode: e.target.value as TermMode })}
        className="h-8 rounded-[var(--radius)] border border-[var(--border)] bg-transparent px-2 text-sm"
        aria-label="Matching"
      >
        <option value="phrase">Phrase</option>
        <option value="stem">Stemmed</option>
      </select>
      {count && (
        <span className="text-xs tabular-nums text-[var(--muted-foreground)]">
          {count.count.toLocaleString()}
          {count.unique > 0 && (
            <span title="Hits only this term keeps in the query">
              {" "}
              · {count.unique.toLocaleString()} unique
            </span>
          )}
        </span>
      )}
      <Button
        variant="ghost"
        size="sm"
        disabled={disabled}
        onClick={onRemove}
        aria-label="Remove term"
      >
        &times;
      </Button>
    </>
  );
}

function NotBlock({
  tree,
  disabled,
  onAdd,
  onTermChange,
  onRemove,
}: {
  tree: QueryTree;
  disabled?: boolean;
  onAdd: (term: QueryTerm) => void;
  onTermChange: (termId: string, next: QueryTerm) => void;
  onRemove: (termId: string) => void;
}) {
  return (
    <section className="rounded-[var(--radius)] border border-dashed border-[var(--border)] p-3">
      <h3 className="text-sm font-medium">Exclude (NOT)</h3>
      <p className="mt-1 text-xs text-[var(--muted-foreground)]">
        Papers matching any of these terms are left out.
      </p>
      <ul className="mt-2 space-y-1.5">
        {tree.not.terms.map((term) => (
          <li key={term.id} className="flex flex-wrap items-center gap-2">
            <TermRow
              term={term}
              disabled={disabled}
              onChange={(next) => onTermChange(term.id, next)}
              onRemove={() => onRemove(term.id)}
            />
          </li>
        ))}
      </ul>
      <div className="mt-2">
        <Button variant="ghost" size="sm" disabled={disabled} onClick={() => onAdd(newTerm())}>
          Add excluded term
        </Button>
      </div>
    </section>
  );
}
