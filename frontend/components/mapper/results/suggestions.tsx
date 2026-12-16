"use client";

/**
 * The suggestions strip under the run status: suggested seeds, search
 * terms to add (into an existing topic or a new one), seeds the search
 * terms miss, and off-topic groups to exclude. Every suggestion can be
 * dismissed for the browser session.
 */
import { ChevronDown, ChevronUp, X } from "lucide-react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import * as React from "react";

import { Menu } from "@/components/mapper/results/menu";
import { useProject } from "@/components/mapper/workspace/project-context";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { formatInt } from "@/lib/format";
import { mapperPatch, type MapperProject } from "@/lib/mapper/api";
import {
  addTermToConcept,
  newId,
  newTerm,
  readTree,
  type QueryConcept,
  type QueryTree,
} from "@/lib/mapper/query-tree";
import { useResultActions } from "@/lib/mapper/result-actions";
import { resultsKey, useResultsView, type ResultRow } from "@/lib/mapper/results";

const storageKey = (projectId: string) => `jb-mapper-suggestions-${projectId}`;

/** Dismissed suggestion keys, kept in sessionStorage for the session. */
function useDismissed(projectId: string) {
  const [dismissed, setDismissed] = React.useState<ReadonlySet<string>>(new Set());
  React.useEffect(() => {
    try {
      const raw = window.sessionStorage.getItem(storageKey(projectId));
      if (raw) setDismissed(new Set(JSON.parse(raw) as string[]));
    } catch {
      // A broken or blocked storage only loses the dismissals.
    }
  }, [projectId]);
  const dismiss = React.useCallback(
    (key: string) => {
      setDismissed((prev) => {
        const next = new Set(prev).add(key);
        try {
          window.sessionStorage.setItem(storageKey(projectId), JSON.stringify([...next]));
        } catch {
          // Without storage the strip still dismisses until reload.
        }
        return next;
      });
    },
    [projectId],
  );
  return { dismissed, dismiss };
}

function DismissButton({ onDismiss, label }: { onDismiss: () => void; label: string }) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onDismiss}
      className="shrink-0 rounded-[var(--radius)] p-1 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
    >
      <X aria-hidden className="size-3.5" />
    </button>
  );
}

function SectionHeading({ children, hint }: { children: React.ReactNode; hint?: string }) {
  return (
    <h3 className="flex items-center gap-1.5 text-xs font-semibold text-[var(--muted-foreground)]">
      {children}
      {hint && (
        <span className="font-normal" aria-hidden>
          ·
        </span>
      )}
      {hint && <span className="font-normal">{hint}</span>}
    </h3>
  );
}

export default function SuggestionsStrip() {
  const t = useTranslations("mapperResults");
  const { data, byId } = useResultsView();
  const { project } = useProject();
  // Collapsed once a run has results (open on click); open while there
  // is nothing to show yet.
  const [openOverride, setOpenOverride] = React.useState<boolean | null>(null);
  const { dismissed, dismiss } = useDismissed(project.id);
  if (!data) return null;

  const s = data.suggestions;
  const seedRows = s.seeds
    .map((id) => byId.get(id))
    .filter((r): r is ResultRow => r !== undefined && !dismissed.has(`seed:${r.work_id}`));
  const terms = s.terms.filter((term) => !dismissed.has(`term:${term.term}`));
  const missed = s.missed_seeds.filter((m) => !dismissed.has(`missed:${m.work_id}`));
  const clusters = s.off_topic_clusters.filter((id) => !dismissed.has(`cluster:${id}`));

  const n = seedRows.length + terms.length + missed.length + clusters.length;
  if (n === 0) return null;
  const open = openOverride ?? data.results.length === 0;

  return (
    <section
      aria-label={t("suggestions.title")}
      className="@container rounded-[var(--radius)] border border-[var(--border)] bg-[var(--brand-tint-bg)]"
    >
      <button
        type="button"
        onClick={() => setOpenOverride(!open)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-4 py-2 text-left text-sm font-semibold"
      >
        {t("suggestions.title")} ({n})
        {open ? (
          <ChevronUp aria-hidden className="ml-auto size-4" />
        ) : (
          <ChevronDown aria-hidden className="ml-auto size-4" />
        )}
      </button>
      {open && (
        <div className="grid gap-x-6 gap-y-4 px-4 pb-3 @[1100px]:grid-cols-2">
          {seedRows.length > 0 && (
            <SuggestionList title={t("suggestions.seedsTitle")} hint={t("suggestions.seedsHint")}>
              {seedRows.map((row) => (
                <SuggestedSeed
                  key={row.work_id}
                  row={row}
                  dismiss={() => dismiss(`seed:${row.work_id}`)}
                />
              ))}
            </SuggestionList>
          )}
          {terms.length > 0 && (
            <SuggestionList title={t("suggestions.termsTitle")}>
              {terms.map((term) => (
                <TermSuggestion
                  key={term.term}
                  term={term.term}
                  count={term.count}
                  dismiss={() => dismiss(`term:${term.term}`)}
                />
              ))}
            </SuggestionList>
          )}
          {missed.length > 0 && (
            <SuggestionList title={t("suggestions.missedTitle")}>
              {missed.map((m) => {
                const row = byId.get(m.work_id);
                return (
                  <li
                    key={m.work_id}
                    className="flex items-start justify-between gap-2 rounded-[var(--radius)] bg-[var(--card)] px-3 py-2 text-sm"
                  >
                    <div className="min-w-0">
                      <p className="line-clamp-2 font-medium">{row?.title ?? `#${m.work_id}`}</p>
                      <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                        {t("suggestions.missedWords", { words: m.words.join(", ") })}
                      </p>
                    </div>
                    <DismissButton
                      label={t("suggestions.dismiss")}
                      onDismiss={() => dismiss(`missed:${m.work_id}`)}
                    />
                  </li>
                );
              })}
            </SuggestionList>
          )}
          {clusters.length > 0 && (
            <SuggestionList title={t("suggestions.clustersTitle")}>
              {clusters.map((id) => (
                <OffTopicCluster key={id} clusterId={id} dismiss={() => dismiss(`cluster:${id}`)} />
              ))}
            </SuggestionList>
          )}
        </div>
      )}
    </section>
  );
}

/** One suggestions column: heading, rows, capped at five with Show more. */
function SuggestionList({
  title,
  hint,
  children,
}: {
  title: string;
  hint?: string;
  children: React.ReactNode;
}) {
  const t = useTranslations("mapperResults");
  const [expanded, setExpanded] = React.useState(false);
  const items = React.Children.toArray(children);
  const visible = expanded ? items : items.slice(0, 5);
  return (
    <div className="min-w-0">
      <SectionHeading hint={hint}>{title}</SectionHeading>
      <ul className="mt-1 grid gap-1">{visible}</ul>
      {items.length > 5 && (
        <button
          type="button"
          onClick={() => setExpanded(!expanded)}
          className="mt-1 text-xs font-medium underline underline-offset-2 hover:text-[var(--muted-foreground)]"
        >
          {expanded
            ? t("suggestions.showLess")
            : t("suggestions.showMore", { count: items.length - 5 })}
        </button>
      )}
    </div>
  );
}

function SuggestedSeed({ row, dismiss }: { row: ResultRow; dismiss: () => void }) {
  const t = useTranslations("mapperResults");
  const { project } = useProject();
  const { setState } = useResultActions(project.id);
  return (
    <li className="flex items-center justify-between gap-2 rounded-[var(--radius)] bg-[var(--card)] px-3 py-2 text-sm">
      <span className="line-clamp-2 min-w-0">{row.title}</span>
      <span className="flex shrink-0 items-center gap-1">
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            setState.mutate({ workIds: [row.work_id], state: "core" });
            dismiss();
          }}
        >
          {t("list.seed")}
        </Button>
        <DismissButton label={t("suggestions.dismiss")} onDismiss={dismiss} />
      </span>
    </li>
  );
}

function TermSuggestion({
  term,
  count,
  dismiss,
}: {
  term: string;
  count: number;
  dismiss: () => void;
}) {
  const t = useTranslations("mapperResults");
  const { project } = useProject();
  const queryClient = useQueryClient();
  const patchTree = useMutation({
    mutationFn: (tree: QueryTree) =>
      mapperPatch<MapperProject>(`/projects/${project.id}`, { query_tree: tree }),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: ["mapper", "project", project.id] });
      void queryClient.invalidateQueries({ queryKey: resultsKey(project.id) });
    },
  });

  const tree = readTree(project.query_tree);
  const add = (conceptId: string | null) => {
    const next = conceptId
      ? addTermToConcept(tree, conceptId, newTerm(term))
      : {
          ...tree,
          concepts: [
            ...tree.concepts,
            {
              id: newId("b"),
              label: term,
              enabled: true,
              terms: [newTerm(term)],
            } satisfies QueryConcept,
          ],
        };
    patchTree.mutate(next);
    dismiss();
  };

  return (
    <li className="flex items-center justify-between gap-2 rounded-[var(--radius)] bg-[var(--card)] px-3 py-2 text-sm">
      <span className="flex min-w-0 items-baseline gap-2">
        <span className="truncate font-medium">{term}</span>
        <Badge variant="muted">{t("suggestions.termCount", { count })}</Badge>
      </span>
      <span className="flex shrink-0 items-center gap-1">
        <Menu
          label={t("suggestions.addToTerms")}
          panelClassName="w-56"
          triggerClassName={buttonVariants({ variant: "outline", size: "sm" })}
          panel={(close) => (
            <>
              <p className="mb-1 text-xs font-semibold text-[var(--muted-foreground)]">
                {t("suggestions.addTo")}
              </p>
              {tree.concepts.map((concept) => (
                <button
                  key={concept.id}
                  type="button"
                  className="block w-full truncate rounded-[var(--radius)] px-2 py-1.5 text-left hover:bg-[var(--muted)]"
                  onClick={() => {
                    add(concept.id);
                    close();
                  }}
                >
                  {concept.label || t("suggestions.untitledTopic")}
                </button>
              ))}
              <button
                type="button"
                className="mt-1 block w-full rounded-[var(--radius)] px-2 py-1.5 text-left font-medium hover:bg-[var(--muted)]"
                onClick={() => {
                  add(null);
                  close();
                }}
              >
                {t("suggestions.newTopic")}
              </button>
            </>
          )}
        >
          {t("suggestions.addToTerms")}
        </Menu>
        <DismissButton label={t("suggestions.dismiss")} onDismiss={dismiss} />
      </span>
    </li>
  );
}

function OffTopicCluster({ clusterId, dismiss }: { clusterId: number; dismiss: () => void }) {
  const t = useTranslations("mapperResults");
  const { data } = useResultsView();
  const { project } = useProject();
  const { setState } = useResultActions(project.id);
  if (!data) return null;
  const cluster = data.clusters.find((c) => c.id === clusterId);
  const exclude = data.results
    .filter((row) => row.cluster === clusterId && row.state !== "excluded")
    .map((row) => row.work_id);
  const count = exclude.length;
  return (
    <li className="flex items-center justify-between gap-2 rounded-[var(--radius)] bg-[var(--card)] px-3 py-2 text-sm">
      <span className="min-w-0 truncate">
        {cluster?.label ?? `#${clusterId}`}
        {cluster && cluster.terms.length > 0 && (
          <span className="block truncate text-xs text-[var(--muted-foreground)]">
            {cluster.terms.slice(0, 4).join(", ")}
          </span>
        )}
      </span>
      <span className="flex shrink-0 items-center gap-1">
        <Button
          variant="outline"
          size="sm"
          disabled={count === 0}
          onClick={() => {
            setState.mutate({ workIds: exclude, state: "excluded" });
            dismiss();
          }}
        >
          {t("suggestions.excludeCluster", { count: formatInt(count) })}
        </Button>
        <DismissButton label={t("suggestions.dismiss")} onDismiss={dismiss} />
      </span>
    </li>
  );
}
