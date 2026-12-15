"use client";

import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useProject } from "@/components/mapper/workspace/project-context";
import { ApiError, mapperGet, mapperPatch, type MapperProject } from "@/lib/mapper/api";
import { readTree } from "@/lib/mapper/query-tree";
import {
  addTerm,
  conceptToTree,
  createConcept,
  readVocabulary,
  type VocabConcept,
  type Vocabulary,
} from "@/lib/mapper/vocabulary";
import type { PhraseRow } from "@/lib/mapper/vocabulary-api";

import VocabularyConcepts from "./vocabulary-concepts";
import VocabularyGrounding from "./vocabulary-grounding";
import VocabularyMissing from "./vocabulary-missing";
import VocabularyPhrases from "./vocabulary-phrases";
import VocabularyQuality from "./vocabulary-quality";
import VocabularyTopics from "./vocabulary-topics";

const BUDGET_ERROR = "The server OpenAlex budget is used up for today; add your own key.";

/** The vocabulary stage: concepts built from phrase candidates and
 * synonyms, saved on the project (debounced, like the query tree).
 * Quality checks, missing concepts, and topics run behind explicit
 * buttons because they spend server budget or compute. */
export default function Stage() {
  const { project, papers } = useProject();
  const projectId = project.id;
  const queryClient = useQueryClient();

  const [vocab, setVocab] = React.useState<Vocabulary>(() => readVocabulary(project.vocabulary));
  const [phrases, setPhrases] = React.useState<PhraseRow[]>([]);
  const [sentLabel, setSentLabel] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const dirtyRef = React.useRef<Vocabulary | null>(null);

  // Debounced save; the query stage saves its tree the same way. The
  // invalidation refreshes the stage-rail concept count.
  React.useEffect(() => {
    dirtyRef.current = vocab;
    const timer = setTimeout(() => {
      const current = dirtyRef.current;
      if (!current) return;
      mapperPatch(`/projects/${projectId}`, { vocabulary: current })
        .then(() => {
          if (dirtyRef.current === current) dirtyRef.current = null;
          queryClient.invalidateQueries({ queryKey: ["mapper", "project", projectId] });
        })
        .catch(() => {
          // keep editing; the next change retries the save
        });
    }, 700);
    return () => clearTimeout(timer);
  }, [vocab, projectId, queryClient]);

  // The quality and missing-concept buttons read the saved vocabulary on
  // the server; flush a pending edit first so they see the last keystroke.
  const flushSave = React.useCallback(async () => {
    const current = dirtyRef.current;
    if (!current) return;
    try {
      await mapperPatch(`/projects/${projectId}`, { vocabulary: current });
      if (dirtyRef.current === current) dirtyRef.current = null;
      void queryClient.invalidateQueries({ queryKey: ["mapper", "project", projectId] });
    } catch {
      // The debounced save retries; the button still runs.
    }
  }, [projectId, queryClient]);

  const sendToQuery = async (concept: VocabConcept) => {
    setError(null);
    try {
      // Read the fresh tree: the query stage may have changed it since
      // this workspace loaded.
      const fresh = await mapperGet<MapperProject>(`/projects/${projectId}`);
      await mapperPatch(`/projects/${projectId}`, {
        query_tree: conceptToTree(readTree(fresh.query_tree), concept),
      });
      void queryClient.invalidateQueries({ queryKey: ["mapper", "project", projectId] });
      setSentLabel(
        concept.name
          ? `"${concept.name}" is now a block in the query.`
          : "A new block was added to the query.",
      );
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 402
          ? BUDGET_ERROR
          : "The query could not be updated.",
      );
    }
  };

  return (
    <div className="mx-auto grid max-w-6xl gap-6 p-4 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <div className="space-y-6">
        <VocabularyConcepts
          vocab={vocab}
          sentLabel={sentLabel}
          onChange={setVocab}
          onSendToQuery={(concept) => void sendToQuery(concept)}
        />
        <VocabularyTopics projectId={projectId} papers={papers} vocab={vocab} onChange={setVocab} />
      </div>
      <div className="space-y-6">
        <VocabularyPhrases
          projectId={projectId}
          phrases={phrases}
          concepts={vocab.concepts}
          onPhrases={setPhrases}
          onAddToConcept={(text, conceptId) => setVocab(addTerm(vocab, conceptId, text))}
          onCreateConcept={(text) => setVocab(createConcept(vocab, "", [text]))}
        />
        <VocabularyGrounding
          projectId={projectId}
          vocab={vocab}
          phrases={phrases.map((p) => p.text)}
          onChange={setVocab}
        />
        <VocabularyQuality projectId={projectId} vocab={vocab} flushSave={flushSave} />
        <VocabularyMissing
          projectId={projectId}
          flushSave={flushSave}
          onCreate={(name, terms) => setVocab(createConcept(vocab, name, terms))}
        />
      </div>
      {error && <p className="text-sm text-[var(--destructive)] lg:col-span-2">{error}</p>}
    </div>
  );
}
