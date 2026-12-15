"use client";

import * as React from "react";
import { GripVertical } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  addTerm,
  addConcept,
  mergeConcepts,
  moveTerm,
  removeConcept,
  removeTerm,
  renameConcept,
  type VocabConcept,
  type Vocabulary,
} from "@/lib/mapper/vocabulary";
import { useProject } from "@/components/mapper/workspace/project-context";

/** The concepts editor: one card per concept, terms moved by drag and
 * drop or, as the keyboard-accessible path, the per-term "Move to"
 * select. Renaming, merging and removal are selects and buttons, never
 * drag-only. Fully controlled; every change flows up through onChange. */
export default function VocabularyConcepts({
  vocab,
  sentLabel,
  onChange,
  onSendToQuery,
}: {
  vocab: Vocabulary;
  sentLabel: string | null;
  onChange: (next: Vocabulary) => void;
  onSendToQuery: (concept: VocabConcept) => void;
}) {
  const [dragging, setDragging] = React.useState<{ conceptId: string; termId: string } | null>(
    null,
  );

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold">Concepts</h2>
        <span className="text-xs text-[var(--muted-foreground)]">
          Each concept becomes one OR block in the query.
        </span>
        <Button
          variant="outline"
          size="sm"
          className="ml-auto"
          onClick={() => onChange(addConcept(vocab))}
        >
          Add concept
        </Button>
      </div>

      {sentLabel && <p className="text-sm text-[var(--muted-foreground)]">{sentLabel}</p>}
      {vocab.concepts.length === 0 && (
        <p className="text-sm text-[var(--muted-foreground)]">
          No concepts yet. Add one, or run Suggest phrases and assign its results.
        </p>
      )}

      {vocab.concepts.map((concept) => (
        <ConceptCard
          key={concept.id}
          concept={concept}
          vocab={vocab}
          dragging={dragging}
          onDragStart={(termId) => setDragging({ conceptId: concept.id, termId })}
          onDrop={() => {
            if (dragging) onChange(moveTerm(vocab, dragging.termId, concept.id));
            setDragging(null);
          }}
          onDragEnd={() => setDragging(null)}
          onChange={onChange}
          onSendToQuery={() => onSendToQuery(concept)}
        />
      ))}
    </section>
  );
}

function ConceptCard({
  concept,
  vocab,
  dragging,
  onDragStart,
  onDrop,
  onDragEnd,
  onChange,
  onSendToQuery,
}: {
  concept: VocabConcept;
  vocab: Vocabulary;
  dragging: { conceptId: string; termId: string } | null;
  onDragStart: (termId: string) => void;
  onDrop: () => void;
  onDragEnd: () => void;
  onChange: (next: Vocabulary) => void;
  onSendToQuery: () => void;
}) {
  const [draft, setDraft] = React.useState("");
  const { select } = useProject();
  const others = vocab.concepts.filter((c) => c.id !== concept.id);
  const labelOf = (c: VocabConcept) => c.name || "Unnamed concept";

  const addDraft = () => {
    if (!draft.trim()) return;
    onChange(addTerm(vocab, concept.id, draft));
    setDraft("");
  };

  return (
    <div
      className="rounded-[var(--radius)] border border-[var(--border)] p-3"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => {
        e.preventDefault();
        onDrop();
      }}
    >
      <div className="flex flex-wrap items-center gap-2">
        <Input
          value={concept.name}
          placeholder="Concept name"
          onChange={(e) => onChange(renameConcept(vocab, concept.id, e.target.value))}
          className="h-8 max-w-56"
          aria-label="Concept name"
        />
        <Badge variant="secondary">{concept.terms.length} terms</Badge>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {others.length > 0 && (
            <select
              value=""
              onChange={(e) => {
                if (e.target.value) onChange(mergeConcepts(vocab, concept.id, e.target.value));
              }}
              className="h-8 rounded-[var(--radius)] border border-[var(--border)] bg-transparent px-2 text-sm"
              aria-label={`Merge "${labelOf(concept)}" into another concept`}
            >
              <option value="">Merge into…</option>
              {others.map((c) => (
                <option key={c.id} value={c.id}>
                  {labelOf(c)}
                </option>
              ))}
            </select>
          )}
          <Button variant="outline" size="sm" onClick={onSendToQuery}>
            Send to query
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => onChange(removeConcept(vocab, concept.id))}
            aria-label={`Remove concept ${labelOf(concept)}`}
          >
            Remove
          </Button>
        </div>
      </div>

      <ul className="mt-2 space-y-1.5">
        {concept.terms.map((term) => (
          <li
            key={term.id}
            draggable
            onDragStart={() => onDragStart(term.id)}
            onDragEnd={onDragEnd}
            className={`flex flex-wrap items-center gap-2 rounded-[var(--radius)] px-1 py-0.5 ${dragging?.termId === term.id ? "opacity-50" : ""}`}
          >
            <GripVertical
              size={14}
              className="shrink-0 text-[var(--muted-foreground)]"
              aria-hidden="true"
            />
            <button
              type="button"
              onClick={() => select({ kind: "term", id: term.id })}
              className="min-w-0 flex-1 break-words text-left text-sm hover:text-[var(--primary-text)] hover:underline"
            >
              {term.text}
            </button>
            {others.length > 0 && (
              <select
                value=""
                onChange={(e) => {
                  if (e.target.value) onChange(moveTerm(vocab, term.id, e.target.value));
                }}
                className="h-8 rounded-[var(--radius)] border border-[var(--border)] bg-transparent px-2 text-sm"
                aria-label={`Move "${term.text}" to another concept`}
              >
                <option value="">Move to…</option>
                {others.map((c) => (
                  <option key={c.id} value={c.id}>
                    {labelOf(c)}
                  </option>
                ))}
              </select>
            )}
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onChange(removeTerm(vocab, concept.id, term.id))}
              aria-label={`Remove term ${term.text}`}
            >
              &times;
            </Button>
          </li>
        ))}
      </ul>

      <div className="mt-2 flex items-center gap-2">
        <Input
          value={draft}
          placeholder="Add a term"
          onChange={(e) => setDraft(e.target.value)}
          className="h-8 max-w-xs"
          aria-label={`Add a term to ${labelOf(concept)}`}
          onKeyDown={(e) => {
            if (e.key === "Enter") addDraft();
          }}
        />
        <Button variant="ghost" size="sm" onClick={addDraft}>
          Add term
        </Button>
      </div>
    </div>
  );
}
