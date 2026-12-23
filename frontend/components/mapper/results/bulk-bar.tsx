"use client";

/**
 * The bulk action bar: shows while rows are checked. State changes and
 * expansions act on the selection; exports run client-side from the
 * checked rows in their visible order.
 */
import { useTranslations } from "next-intl";

import { downloadResultsCsv, downloadResultsRis } from "@/components/mapper/results/exports";
import { StartError } from "@/components/mapper/start-error";
import { useProject } from "@/components/mapper/workspace/project-context";
import { Button } from "@/components/ui/button";
import { reasonText } from "@/lib/mapper/reasons";
import { useResultActions } from "@/lib/mapper/result-actions";
import { useResultsView } from "@/lib/mapper/results";

const EXPAND_LIMIT = 50;

export default function BulkBar() {
  const t = useTranslations("mapperResults");
  const tReasons = useTranslations("mapperResults");
  const { project } = useProject();
  const { checked, setChecked, visible } = useResultsView();
  const { setState, expand } = useResultActions(project.id);
  if (checked.size === 0) return null;

  const selected = visible.filter((row) => checked.has(row.work_id));
  const ids = selected.map((row) => row.work_id);
  const overLimit = ids.length > EXPAND_LIMIT;
  const reasonsText = (row: (typeof selected)[number]) =>
    row.reasons.map((reason) => reasonText(reason, tReasons)).join(" | ");

  return (
    <div
      role="toolbar"
      aria-label={t("bulk.selected", { count: ids.length })}
      className="flex flex-wrap items-center gap-2 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-3 py-2"
    >
      <span className="text-sm font-semibold tabular-nums">
        {t("bulk.selected", { count: ids.length })}
      </span>
      <Button variant="ghost" size="sm" onClick={() => setChecked(visible.map((r) => r.work_id))}>
        {t("bulk.selectAll", { count: visible.length })}
      </Button>
      <Button variant="ghost" size="sm" onClick={() => setChecked([])}>
        {t("bulk.clear")}
      </Button>
      <span aria-hidden className="mx-1 h-5 border-l border-[var(--border)]" />
      <Button
        variant="outline"
        size="sm"
        onClick={() => setState.mutate({ workIds: ids, state: "core" })}
      >
        {t("bulk.seeds")}
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() => setState.mutate({ workIds: ids, state: "included" })}
      >
        {t("bulk.keep")}
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() => setState.mutate({ workIds: ids, state: "excluded" })}
      >
        {t("bulk.exclude")}
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() => expand.mutate({ workIds: ids.slice(0, EXPAND_LIMIT), direction: "citing" })}
      >
        {t("bulk.citing")}
      </Button>
      <Button
        variant="outline"
        size="sm"
        onClick={() =>
          expand.mutate({ workIds: ids.slice(0, EXPAND_LIMIT), direction: "references" })
        }
      >
        {t("bulk.references")}
      </Button>
      <span aria-hidden className="mx-1 h-5 border-l border-[var(--border)]" />
      <Button variant="outline" size="sm" onClick={() => void downloadResultsRis(selected)}>
        {t("bulk.exportRis")}
      </Button>
      <Button variant="outline" size="sm" onClick={() => downloadResultsCsv(selected, reasonsText)}>
        {t("bulk.exportCsv")}
      </Button>
      {overLimit && (
        <span className="text-xs text-[var(--muted-foreground)]">{t("bulk.expandNote")}</span>
      )}
      {setState.isPending || expand.isPending ? (
        <span className="text-xs text-[var(--muted-foreground)]" role="status">
          …
        </span>
      ) : null}
      <StartError error={expand.error} />
    </div>
  );
}
