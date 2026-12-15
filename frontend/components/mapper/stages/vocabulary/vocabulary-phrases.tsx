"use client";

import * as React from "react";

import { Button } from "@/components/ui/button";
import { InfoTip } from "@/components/ui/hint";
import { ApiError, mapperPost } from "@/lib/mapper/api";
import type { AbbreviationRow, PhrasesOut, PhraseRow } from "@/lib/mapper/vocabulary-api";
import type { VocabConcept } from "@/lib/mapper/vocabulary";

/** Phrase candidates from the brief and the core papers (RAKE plus
 * abbreviation pairs, MMR-ranked on the server). Assign each phrase to
 * a concept with the select, or send it to a new concept. */
export default function VocabularyPhrases({
  projectId,
  phrases,
  concepts,
  onPhrases,
  onAddToConcept,
  onCreateConcept,
}: {
  projectId: string;
  phrases: PhraseRow[];
  concepts: VocabConcept[];
  onPhrases: (rows: PhraseRow[]) => void;
  onAddToConcept: (text: string, conceptId: string) => void;
  onCreateConcept: (text: string) => void;
}) {
  const [abbrevs, setAbbrevs] = React.useState<AbbreviationRow[]>([]);
  const [nTexts, setNTexts] = React.useState<number | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const suggest = async () => {
    setBusy(true);
    setError(null);
    try {
      const data = await mapperPost<PhrasesOut>(`/projects/${projectId}/vocabulary/phrases`);
      onPhrases(data.phrases);
      setAbbrevs(data.abbreviations);
      setNTexts(data.n_texts);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 402
          ? "The server OpenAlex budget is used up for today; add your own key."
          : "The phrase suggestion failed.",
      );
    } finally {
      setBusy(false);
    }
  };

  const assign = (text: string, conceptId: string) => {
    if (conceptId === "new") onCreateConcept(text);
    else onAddToConcept(text, conceptId);
  };

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold">Phrase candidates</h2>
        <InfoTip
          label="phrase candidates"
          content="Noun phrases from the project brief and the core papers, ranked by how close they sit to the brief. Phrases with numbers or stop-word edges are dropped, and a phrase needs support from at least two core papers (one when the core is two papers or fewer) so one-off abstract wording does not become search vocabulary. Assign the useful ones to a concept."
        />
        <Button size="sm" className="ml-auto" disabled={busy} onClick={() => void suggest()}>
          {busy ? "Reading texts…" : "Suggest phrases"}
        </Button>
      </div>

      {error && <p className="text-sm text-[var(--destructive)]">{error}</p>}
      {nTexts === 0 && (
        <p className="text-sm text-[var(--muted-foreground)]">
          Nothing to read yet — add the brief or core papers in stage 1.
        </p>
      )}

      {phrases.length > 0 && (
        <>
          <p className="text-xs text-[var(--muted-foreground)]">
            The first number is the phrase&apos;s closeness to the brief, 1 is closest. &ldquo;In
            N&rdquo; counts the core papers containing it. With the background sample built, the
            rank follows how much more often the phrase appears in your core papers than in OpenAlex
            at large (log-ratio).
          </p>
          <ul className="space-y-1.5">
            {phrases.map((p) => (
              <li key={p.text} className="flex flex-wrap items-center gap-2">
                <span className="min-w-0 flex-1 break-words text-sm">{p.text}</span>
                <span className="tabular-nums text-xs text-[var(--muted-foreground)]">
                  {p.relevance.toFixed(2)} · in {p.df_core}
                </span>
                {typeof p.log_ratio === "number" && (
                  <span className="tabular-nums text-xs text-[var(--muted-foreground)]">
                    log-ratio {p.log_ratio.toFixed(2)}
                  </span>
                )}
                <AssignSelect
                  concepts={concepts}
                  onAssign={(conceptId) => assign(p.text, conceptId)}
                  label={`Assign "${p.text}" to a concept`}
                />
              </li>
            ))}
          </ul>
        </>
      )}

      {abbrevs.length > 0 && (
        <div className="space-y-2">
          <h3 className="text-sm font-semibold">Abbreviations in the core papers</h3>
          <ul className="space-y-1.5">
            {abbrevs.map((a) => (
              <li key={`${a.short}-${a.long}`} className="flex flex-wrap items-center gap-2">
                <span className="text-sm">
                  <span className="font-medium">{a.short}</span> — {a.long}
                </span>
                <AssignSelect
                  concepts={concepts}
                  onAssign={(conceptId) => assign(a.long, conceptId)}
                  label={`Assign "${a.long}" to a concept`}
                />
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

/** The shared assign select; also the keyboard path into the concepts
 * editor. Empty concepts list renders nothing (the concepts card has
 * the Add concept button). */
export function AssignSelect({
  concepts,
  onAssign,
  label,
}: {
  concepts: VocabConcept[];
  onAssign: (conceptId: string) => void;
  label: string;
}) {
  if (concepts.length === 0) return null;
  return (
    <select
      value=""
      onChange={(e) => {
        if (e.target.value) onAssign(e.target.value);
      }}
      className="h-8 rounded-[var(--radius)] border border-[var(--border)] bg-transparent px-2 text-sm"
      aria-label={label}
    >
      <option value="">Add to concept…</option>
      {concepts.map((c) => (
        <option key={c.id} value={c.id}>
          {c.name || "Unnamed concept"}
        </option>
      ))}
      <option value="new">New concept</option>
    </select>
  );
}
