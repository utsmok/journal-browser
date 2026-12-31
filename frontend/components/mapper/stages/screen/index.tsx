"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import * as React from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { InfoTip } from "@/components/ui/hint";
import { Input } from "@/components/ui/input";
import { useProject } from "@/components/mapper/workspace/project-context";
import { ApiError, mapperGet, mapperPost, mapperPut, type MapperPaper } from "@/lib/mapper/api";
import {
  ScreeningModel,
  TfidfCorpus,
  corpusFingerprint,
  type ScreenItem,
} from "@/lib/mapper/screening";
import { useShortcuts } from "@/lib/mapper/use-shortcuts";
import type { components } from "@/lib/api-types";

type ScreeningItems = components["schemas"]["ScreeningItemsOut"];

/** Common exclusion reasons; "other" opens a free-text note. */
const EXCLUSION_REASON_KEYS = [
  "reasonPopulation",
  "reasonIntervention",
  "reasonOutcome",
  "reasonDesign",
  "reasonPublicationType",
  "reasonOther",
] as const;

export default function ScreenStage() {
  const t = useTranslations("mapper");
  const { project } = useProject();
  const queryClient = useQueryClient();
  const itemsKey = React.useMemo(
    () => ["mapper", "project", project.id, "screening-items"] as const,
    [project.id],
  );
  const itemsQuery = useQuery({
    queryKey: itemsKey,
    queryFn: ({ signal }) =>
      mapperGet<ScreeningItems>(`/projects/${project.id}/screening/items`, undefined, signal),
  });

  const [skipIds, setSkipIds] = React.useState<Record<number, true>>({});
  const [lastLabeled, setLastLabeled] = React.useState<number | null>(null);
  const [reasonKey, setReasonKey] = React.useState<string>("reasonPopulation");
  const [reasonNote, setReasonNote] = React.useState("");
  const [cursor, setCursor] = React.useState(0);

  const items = React.useMemo(
    () => (itemsQuery.data?.items ?? []) as ScreenItem[],
    [itemsQuery.data],
  );
  const corpusKey = React.useMemo(() => corpusFingerprint(items), [items]);
  const corpus = React.useMemo(
    () => new TfidfCorpus(items),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- corpusKey fingerprints work_id, title, and abstract for every item
    [corpusKey],
  );
  const model = React.useMemo(() => new ScreeningModel(corpus, items), [corpus, items]);
  const queue = React.useMemo(() => model.rank().filter((id) => !skipIds[id]), [model, skipIds]);
  const cursorIndex = queue.length > 0 ? Math.min(cursor, queue.length - 1) : 0;
  const current = queue.length > 0 ? model.byId.get(queue[cursorIndex]) : undefined;
  const stop = React.useMemo(() => model.stopping(), [model]);
  const exclusionReason =
    reasonKey === "reasonOther" ? reasonNote.trim() : t(`screen.${reasonKey}`);

  const label = useMutation({
    mutationFn: (vars: {
      workId: number;
      label: "relevant" | "irrelevant" | null;
      reason?: string;
    }) =>
      mapperPost<MapperPaper>(`/projects/${project.id}/screening/label`, {
        work_id: vars.workId,
        label: vars.label,
        reason: vars.reason || null,
      }),
    onSuccess: (_paper, vars) => {
      queryClient.setQueryData<ScreeningItems>(itemsKey, (old) =>
        old
          ? {
              items: old.items.map((item) =>
                item.work_id === vars.workId
                  ? {
                      ...item,
                      state:
                        vars.label === "relevant"
                          ? "included"
                          : vars.label === "irrelevant"
                            ? "excluded"
                            : "candidate",
                      screening_label: vars.label,
                      note: vars.reason || item.note,
                    }
                  : item,
              ),
            }
          : old,
      );
      setLastLabeled(vars.label ? vars.workId : null);
      setReasonNote("");
    },
  });

  // c marks the shown paper core; the paper leaves the queue once the
  // items list refetches, the same way a label removes it.
  const markCore = useMutation({
    mutationFn: (workId: number) =>
      mapperPut<MapperPaper>(`/projects/${project.id}/papers/${workId}`, { state: "core" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: itemsKey });
      void queryClient.invalidateQueries({
        queryKey: ["mapper", "project", project.id, "papers"],
      });
      void queryClient.invalidateQueries({
        queryKey: ["mapper", "project", project.id, "explore"],
      });
    },
  });

  // j/k move through the queue, c/i/x/u judge the shown card; all keys
  // are inert while typing (the hook's job).
  useShortcuts({
    onMove: (delta) => setCursor((index) => Math.max(Math.min(index + delta, queue.length - 1), 0)),
    onCore: () => {
      if (current && !markCore.isPending) markCore.mutate(current.work_id);
    },
    onInclude: () => {
      if (current && !label.isPending) {
        label.mutate({ workId: current.work_id, label: "relevant" });
      }
    },
    onExclude: () => {
      if (current && !label.isPending) {
        label.mutate({ workId: current.work_id, label: "irrelevant", reason: exclusionReason });
      }
    },
    onUndo: () => {
      if (lastLabeled !== null && !label.isPending) {
        label.mutate({ workId: lastLabeled, label: null });
      }
    },
  });

  if (itemsQuery.isPending) {
    return <p className="text-sm text-[var(--muted-foreground)]">{t("screen.loading")}</p>;
  }
  if (itemsQuery.isError) {
    return (
      <p className="text-sm text-[var(--muted-foreground)]">
        {itemsQuery.error instanceof ApiError && itemsQuery.error.status === 404
          ? t("projects.missing")
          : t("screen.loadError")}
      </p>
    );
  }
  // Core papers are priors, not queue rows; with nothing screenable there
  // is no queue and no stopping test.
  if (model.labeledCount === 0 && model.candidateCount === 0) {
    return <p className="text-sm text-[var(--muted-foreground)]">{t("screen.empty")}</p>;
  }

  const labeled = model.labeledCount;
  const screenable = labeled + model.candidateCount;
  const reason = current ? model.reason(current.work_id) : null;

  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-4">
      <section aria-label={t("screen.stoppingHeading")} className="flex flex-col gap-1">
        <div className="flex items-center gap-2 text-sm">
          <progress
            aria-label={t("screen.progressLabel")}
            className="w-48 accent-[var(--primary)]"
            max={screenable}
            value={labeled}
          />
          <span className="text-[var(--muted-foreground)]">
            {t("screen.progress", { labeled, total: screenable })}
          </span>
        </div>
        <p className="text-sm">
          {t("screen.found", { count: stop.found })}{" "}
          {stop.canStop ? (
            <Badge variant="secondary">{t("screen.canStop")}</Badge>
          ) : (
            <span className="text-[var(--muted-foreground)]">{t("screen.keepGoing")}</span>
          )}
          <InfoTip
            label={t("screen.stoppingHeading")}
            content={t("screen.stoppingHint")}
            className="ml-1"
          />
        </p>
        <p className="text-xs text-[var(--muted-foreground)]">
          {stop.canStop
            ? t("screen.stoppingLineReached", { remaining: stop.remainingUpper ?? 0 })
            : t("screen.stoppingLineWaiting", { confidence: Math.round(stop.confidence * 100) })}
        </p>
      </section>

      {current === undefined ? (
        <p className="text-sm text-[var(--muted-foreground)]">{t("screen.queueDone")}</p>
      ) : (
        <article className="flex flex-col gap-3 border border-[var(--border)] bg-[var(--card)] p-4">
          <h2 className="text-lg font-semibold leading-snug">{current.title}</h2>
          <p className="text-xs text-[var(--muted-foreground)]">
            {[current.year, current.venue, current.doi].filter(Boolean).join(" · ")}
          </p>
          {reason && (reason.matchedTerms.length > 0 || reason.citesCore > 0) ? (
            <p className="text-xs text-[var(--muted-foreground)]">
              {reason.matchedTerms.length > 0
                ? t("screen.reasonTerms", { terms: reason.matchedTerms.join(", ") })
                : ""}{" "}
              {reason.citesCore > 0 ? t("screen.reasonCites", { count: reason.citesCore }) : ""}
            </p>
          ) : null}
          {current.abstract ? (
            <p className="text-sm leading-relaxed">{current.abstract}</p>
          ) : (
            <p className="text-xs text-[var(--muted-foreground)]">{t("screen.noAbstract")}</p>
          )}
          <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border)] pt-3">
            <Button
              size="sm"
              onClick={() => label.mutate({ workId: current.work_id, label: "relevant" })}
              disabled={label.isPending}
            >
              {t("screen.include")}
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() =>
                label.mutate({
                  workId: current.work_id,
                  label: "irrelevant",
                  reason: exclusionReason,
                })
              }
              disabled={label.isPending}
            >
              {t("screen.exclude")}
            </Button>
            <select
              aria-label={t("screen.reasonLabel")}
              value={reasonKey}
              onChange={(event) => setReasonKey(event.target.value)}
              className="rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1.5 text-sm"
            >
              {EXCLUSION_REASON_KEYS.map((key) => (
                <option key={key} value={key}>
                  {t(`screen.${key}`)}
                </option>
              ))}
            </select>
            {reasonKey === "reasonOther" ? (
              <FormField
                label={t("screen.reasonNoteLabel")}
                srOnlyLabel
                className="min-w-40 flex-1"
              >
                {(fieldProps) => (
                  <Input
                    {...fieldProps}
                    value={reasonNote}
                    onChange={(event) => setReasonNote(event.target.value)}
                    placeholder={t("screen.reasonPlaceholder")}
                    className="h-auto border-[var(--border)] px-2 py-1.5 text-sm min-[1024px]:h-auto"
                  />
                )}
              </FormField>
            ) : null}
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setSkipIds({ ...skipIds, [current.work_id]: true })}
              disabled={label.isPending}
            >
              {t("screen.skip")}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => lastLabeled && label.mutate({ workId: lastLabeled, label: null })}
              disabled={lastLabeled === null || label.isPending}
            >
              {t("screen.undo")}
            </Button>
            <InfoTip
              label={t("screen.shortcutsTitle")}
              content={t("screen.shortcutsHint")}
              className="ml-auto"
            />
          </div>
        </article>
      )}
    </div>
  );
}
