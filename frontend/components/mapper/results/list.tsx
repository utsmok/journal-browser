"use client";

/**
 * The list view: guided-finder style result cards with reasons, score
 * bar and inline actions, 50 rows at a time, j/k to move the focus and
 * x to toggle the check.
 */
import { Check } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { useProject } from "@/components/mapper/workspace/project-context";
import { ShowMoreButton, usePageLimit } from "@/components/mapper/results/pager";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatInt } from "@/lib/format";
import { reasonText } from "@/lib/mapper/reasons";
import { useShortcuts } from "@/lib/mapper/use-shortcuts";
import { useResultActions } from "@/lib/mapper/result-actions";
import { useResultsView, type ResultRow } from "@/lib/mapper/results";
import { cn } from "@/lib/utils";

export default function ListRows() {
  const { project } = useProject();
  const { visible, checked, toggleChecked, focused, focus } = useResultsView();
  const { setState } = useResultActions(project.id);
  const { limit, hasMore, more } = usePageLimit(visible.length);

  useShortcuts({
    onMove: (delta) => {
      if (visible.length === 0) return;
      const index = focused === null ? -1 : visible.findIndex((r) => r.work_id === focused);
      const next = Math.min(Math.max(index + delta, 0), visible.length - 1);
      focus(visible[next].work_id);
    },
    onExclude: () => {
      if (focused !== null) toggleChecked(focused);
    },
  });

  React.useEffect(() => {
    if (focused === null) return;
    document.getElementById(`result-${focused}`)?.scrollIntoView({ block: "nearest" });
  }, [focused]);

  const page = visible.slice(0, limit);

  return (
    <div className="grid gap-2">
      {page.map((row) => (
        <ListCard
          key={row.work_id}
          row={row}
          checked={checked.has(row.work_id)}
          focused={focused === row.work_id}
          onToggle={() => toggleChecked(row.work_id)}
          onFocus={() => focus(row.work_id)}
          onState={(state) => setState.mutate({ workIds: [row.work_id], state })}
        />
      ))}
      {hasMore && <ShowMoreButton onClick={more} />}
    </div>
  );
}

function ListCard({
  row,
  checked,
  focused,
  onToggle,
  onFocus,
  onState,
}: {
  row: ResultRow;
  checked: boolean;
  focused: boolean;
  onToggle: () => void;
  onFocus: () => void;
  onState: (state: "core" | "included" | "excluded") => void;
}) {
  const t = useTranslations("mapperResults");
  return (
    <article
      id={`result-${row.work_id}`}
      className={cn(
        "rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-3",
        focused && "ring-2 ring-[var(--ring)]",
      )}
    >
      <div className="flex items-start gap-3">
        <input
          type="checkbox"
          checked={checked}
          onChange={onToggle}
          aria-label={t("list.select")}
          className="mt-1 size-4"
        />
        <Badge variant="muted" className="tabular-nums">
          {row.rank}
        </Badge>
        <div className="min-w-0 flex-1">
          <button
            type="button"
            onClick={onFocus}
            className="text-left text-base font-semibold leading-snug underline-offset-2 hover:text-[var(--primary-text)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          >
            {row.title}
          </button>
          <p className="mt-0.5 text-sm text-[var(--muted-foreground)]">
            {[row.authors.join(", "), row.venue, row.year !== null ? String(row.year) : null]
              .filter(Boolean)
              .join(" · ")}
            {" · "}
            {t("list.citations", { count: formatInt(row.cited_by_count) })}
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5">
            <div className="flex items-center gap-2" title={t("list.match")}>
              <div aria-hidden className="h-2 w-24 overflow-hidden rounded-full bg-[var(--muted)]">
                <div
                  className="h-full rounded-full bg-[var(--primary)]"
                  style={{ width: `${Math.max(2, Math.round(row.score))}%` }}
                />
              </div>
              <span className="text-xs font-semibold tabular-nums">{Math.round(row.score)}</span>
            </div>
            {row.reasons.slice(0, 3).map((reason, i) => (
              <span
                key={`${reason.kind}-${i}`}
                className="rounded-[var(--radius)] bg-[var(--muted)]/60 px-2 py-1 text-xs text-[var(--foreground)]"
              >
                {reasonText(reason, t)}
              </span>
            ))}
            {row.methods.map((m) => (
              <Badge key={m} variant="outline">
                {t(`methods_short.${m}`)}
              </Badge>
            ))}
            {row.new && <Badge variant="secondary">{t("list.new")}</Badge>}
            {row.state === "core" && <Badge variant="default">{t("state.core")}</Badge>}
            {row.state === "included" && <Badge variant="secondary">{t("state.included")}</Badge>}
            {row.is_retracted && <Badge variant="destructive">{t("list.retracted")}</Badge>}
          </div>
        </div>
        <div className="flex shrink-0 flex-col gap-1">
          {row.state !== "included" && (
            <Button variant="outline" size="sm" onClick={() => onState("included")}>
              <Check aria-hidden className="size-3.5" />
              {t("list.keep")}
            </Button>
          )}
          {row.state !== "excluded" && (
            <Button variant="outline" size="sm" onClick={() => onState("excluded")}>
              {t("list.exclude")}
            </Button>
          )}
          {row.state !== "core" && (
            <Button variant="outline" size="sm" onClick={() => onState("core")}>
              {t("list.seed")}
            </Button>
          )}
        </div>
      </div>
    </article>
  );
}
