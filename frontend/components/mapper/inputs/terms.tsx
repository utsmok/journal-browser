"use client";

/**
 * Search terms: a simple editor over the project's query tree. One row
 * per topic (a concept block): term chips combined with OR, topics
 * combined with AND. Saves debounced (700 ms) like the Search string
 * tab's editor and shows the compiled preview string.
 */
import * as React from "react";
import { X } from "lucide-react";
import { useTranslations } from "next-intl";

import { Section } from "@/components/mapper/inputs/section";
import { useInvalidateInputs } from "@/components/mapper/inputs/use-inputs";
import { useProject } from "@/components/mapper/workspace/project-context";
import { Button } from "@/components/ui/button";
import { mapperPatch, mapperPost } from "@/lib/mapper/api";
import {
  addTermToConcept,
  isEmptyTree,
  newConcept,
  newTerm,
  readTree,
  type QueryTree,
} from "@/lib/mapper/query-tree";
import type { PreviewOut } from "@/lib/mapper/query-api";

export function TermsSection({ onEditFull }: { onEditFull: () => void }) {
  const t = useTranslations("mapperWorkspace");
  const { project } = useProject();
  const projectId = project.id;
  const invalidate = useInvalidateInputs();

  const [tree, setTree] = React.useState<QueryTree>(() => readTree(project.query_tree));
  const [preview, setPreview] = React.useState<string | null>(null);
  const dirtyRef = React.useRef<QueryTree | null>(null);

  // Save on edits; the preview is a free local call on the server.
  React.useEffect(() => {
    dirtyRef.current = tree;
    const timer = setTimeout(async () => {
      const current = dirtyRef.current;
      if (!current) return;
      try {
        await mapperPatch(`/projects/${projectId}`, { query_tree: current });
        const data = await mapperPost<PreviewOut>(`/projects/${projectId}/query/preview`, {
          tree: current,
        });
        setPreview(data.query_string);
        invalidate();
      } catch {
        // keep the editor usable when a save fails; the next edit retries
      }
    }, 700);
    return () => clearTimeout(timer);
  }, [tree, projectId, invalidate]);

  const addTerm = (conceptId: string, text: string) => {
    const trimmed = text.trim();
    if (!trimmed) return;
    setTree(
      addTermToConcept(
        tree,
        conceptId,
        newTerm(trimmed, "ta", trimmed.includes(" ") ? "phrase" : "stem"),
      ),
    );
  };

  return (
    <Section
      id="inputs-terms"
      title={t("terms.title")}
      hint={t("terms.hint")}
      action={
        <button
          type="button"
          onClick={onEditFull}
          className="text-xs text-[var(--primary-text,#334155)] underline-offset-2 hover:underline"
        >
          {t("terms.editFull")}
        </button>
      }
    >
      {tree.concepts.length === 0 && (
        <p className="text-sm text-[var(--muted-foreground)]">{t("terms.empty")}</p>
      )}
      <ul className="space-y-2">
        {tree.concepts.map((concept, index) => (
          <li
            key={concept.id}
            className="rounded-[var(--radius)] border border-[var(--border)] p-2"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-[var(--muted-foreground)]">
                {concept.label || t("terms.topic", { number: index + 1 })}
              </span>
              <button
                type="button"
                aria-label={t("terms.removeTopic")}
                onClick={() =>
                  setTree({
                    ...tree,
                    concepts: tree.concepts.filter((c) => c.id !== concept.id),
                  })
                }
                className="rounded-[var(--radius)] p-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
              >
                <X className="size-3.5" aria-hidden />
              </button>
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-1">
              {concept.terms.map((term) => (
                <span
                  key={term.id}
                  className="inline-flex items-center gap-1 rounded-full bg-[var(--muted)] px-2 py-0.5 text-xs"
                >
                  {term.text}
                  <button
                    type="button"
                    aria-label={t("terms.removeTerm", { term: term.text })}
                    onClick={() =>
                      setTree({
                        ...tree,
                        concepts: tree.concepts.map((c) =>
                          c.id === concept.id
                            ? { ...c, terms: c.terms.filter((x) => x.id !== term.id) }
                            : c,
                        ),
                      })
                    }
                    className="text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
                  >
                    <X className="size-3" aria-hidden />
                  </button>
                </span>
              ))}
            </div>
            <TopicTermInput onAdd={(text) => addTerm(concept.id, text)} />
          </li>
        ))}
      </ul>
      <Button
        variant="outline"
        size="sm"
        className="mt-2"
        onClick={() =>
          setTree({ ...tree, concepts: [...tree.concepts, { ...newConcept(), terms: [] }] })
        }
      >
        {t("terms.addTopic")}
      </Button>
      <div className="mt-2">
        <p className="text-xs font-medium text-[var(--muted-foreground)]">
          {t("terms.previewTitle")}
        </p>
        <code className="block break-words text-xs text-[var(--muted-foreground)]">
          {preview || (isEmptyTree(tree) ? t("terms.previewEmpty") : "")}
        </code>
      </div>
    </Section>
  );
}

function TopicTermInput({ onAdd }: { onAdd: (text: string) => void }) {
  const t = useTranslations("mapperWorkspace");
  const [text, setText] = React.useState("");
  const submit = () => {
    onAdd(text);
    setText("");
  };
  return (
    <form
      className="mt-1 flex gap-1"
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
    >
      <input
        aria-label={t("terms.addTerm")}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder={t("terms.topicPlaceholder")}
        className="w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1 text-sm"
      />
      <Button type="submit" variant="outline" size="sm" disabled={text.trim() === ""}>
        {t("terms.addTerm")}
      </Button>
    </form>
  );
}
