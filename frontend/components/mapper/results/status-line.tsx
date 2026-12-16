"use client";

/**
 * The run status line at the top of the Results tab: a short guide
 * before the first run, the stage and per-method counts while running,
 * the summary with cost and saturation after, a message on failure.
 */
import { useTranslations } from "next-intl";
import * as React from "react";

import { Hint } from "@/components/ui/hint";

import { formatInt } from "@/lib/format";
import { useResultsView } from "@/lib/mapper/results";
import { cn } from "@/lib/utils";

const KNOWN_STAGES: Record<string, true> = {
  keyword: true,
  semantic: true,
  references: true,
  citing: true,
  related: true,
  recommended: true,
  expanded: true,
  fuse: true,
  rank: true,
  embed: true,
  similarity: true,
  clusters: true,
  layout: true,
};

export default function StatusLine() {
  const t = useTranslations("mapperResults");
  const { data, filters, setFilters } = useResultsView();
  if (!data) return null;

  const run = data.run;
  const enabled = run.methods.filter((m) => m.enabled);
  const nMethods = enabled.length;
  const hasResults = data.results.length > 0;

  if (run.status === "failed") {
    return (
      <p role="status" className="text-sm text-[var(--destructive)]">
        {t("status.failed")}
      </p>
    );
  }

  if (run.status === "idle" && !hasResults) {
    return (
      <p role="status" className="text-sm text-[var(--muted-foreground)]">
        {t("status.guide")}
      </p>
    );
  }

  if (run.status === "running") {
    const stage = run.stage ?? "";
    const stageWords = KNOWN_STAGES[stage] ? t(`stages.${stage}`) : t("status.working", { stage });
    return (
      <div role="status" className="text-sm">
        <p>
          {t("status.running")}
          {stageWords && <span className="text-[var(--muted-foreground)]">: {stageWords}</span>}
        </p>
        <p className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-[var(--muted-foreground)]">
          {enabled.map((m) => (
            <span key={m.method}>
              {t("status.methodCount", {
                method: t(`methods.${m.method}`),
                count: formatInt(m.found),
              })}
            </span>
          ))}
        </p>
      </div>
    );
  }

  // done (or an earlier finished run still on screen).
  const total = data.results.length;
  const saturation = data.suggestions.saturation;
  return (
    <div role="status" className="text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold">
          {t("status.done", { count: total, methods: nMethods })}
        </span>
        {enabled.map((m) => {
          const active = filters.methods.includes(m.method);
          const chip = (
            <button
              type="button"
              aria-pressed={active}
              onClick={() =>
                setFilters({
                  methods: active
                    ? filters.methods.filter((x) => x !== m.method)
                    : [...filters.methods, m.method],
                })
              }
              className={cn(
                "rounded-full border px-2.5 py-0.5 text-xs font-medium transition-colors",
                active
                  ? "border-[var(--primary)] bg-[var(--brand-tint-bg)] text-[var(--foreground)]"
                  : "border-[var(--border)] text-[var(--muted-foreground)] hover:bg-[var(--muted)]",
                m.note && "border-dashed",
                m.note && !active && "bg-[var(--muted)]",
              )}
            >
              {t(`methods.${m.method}`)} {formatInt(m.found)}
            </button>
          );
          return (
            <React.Fragment key={m.method}>
              {m.note ? <Hint content={m.note}>{chip}</Hint> : chip}
            </React.Fragment>
          );
        })}
        <span className="text-xs text-[var(--muted-foreground)]">
          {t("status.cost", { usd: `$${run.usd.toFixed(2)}` })}
        </span>
      </div>
      {(saturation.has_previous || run.inputs_changed) && (
        <p className="mt-1 text-xs text-[var(--muted-foreground)]">
          {saturation.has_previous
            ? t("status.saturation", { new: formatInt(saturation.new_in_top50) })
            : ""}
          {saturation.has_previous && run.inputs_changed ? " " : ""}
          {run.inputs_changed ? t("status.inputsChanged") : ""}
        </p>
      )}
    </div>
  );
}
