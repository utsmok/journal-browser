"use client";

/**
 * Search string tab: the Boolean editor with counts, harvest and
 * exports (the old query stage), plus the vocabulary term checks and
 * the missing-concepts scan. The vocabulary tools read the saved
 * vocabulary on the server, so this tab owns the debounced save.
 */
import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";

import QueryStage from "@/components/mapper/stages/query";
import VocabularyMissing from "@/components/mapper/stages/vocabulary/vocabulary-missing";
import VocabularyQuality from "@/components/mapper/stages/vocabulary/vocabulary-quality";
import { useProject } from "@/components/mapper/workspace/project-context";
import { mapperPatch } from "@/lib/mapper/api";
import { createConcept, readVocabulary, type Vocabulary } from "@/lib/mapper/vocabulary";

export function SearchStringTab() {
  const { project } = useProject();
  const projectId = project.id;
  const queryClient = useQueryClient();

  const [vocab, setVocab] = React.useState<Vocabulary>(() => readVocabulary(project.vocabulary));
  const dirtyRef = React.useRef<Vocabulary | null>(null);

  // Debounced save, the same way the old vocabulary stage saved.
  React.useEffect(() => {
    dirtyRef.current = vocab;
    const timer = setTimeout(() => {
      const current = dirtyRef.current;
      if (!current) return;
      mapperPatch(`/projects/${projectId}`, { vocabulary: current })
        .then(() => {
          if (dirtyRef.current === current) dirtyRef.current = null;
          void queryClient.invalidateQueries({ queryKey: ["mapper", "project", projectId] });
        })
        .catch(() => {
          // keep editing; the next change retries the save
        });
    }, 700);
    return () => clearTimeout(timer);
  }, [vocab, projectId, queryClient]);

  // The term checks and the missing-concept scan read the saved
  // vocabulary on the server; flush a pending edit first.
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

  return (
    <div>
      <QueryStage />
      <section className="mx-auto max-w-5xl space-y-6 px-4 pb-8">
        <VocabularyQuality projectId={projectId} vocab={vocab} flushSave={flushSave} />
        <VocabularyMissing
          projectId={projectId}
          flushSave={flushSave}
          onCreate={(name, terms) => setVocab(createConcept(vocab, name, terms))}
        />
      </section>
    </div>
  );
}
