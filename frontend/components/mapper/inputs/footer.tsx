"use client";

/**
 * Sticky footer of the inputs panel: the price estimate of the next
 * run (refetched whenever inputs change), the "inputs changed" note,
 * and the Update results button with live progress while a run is in
 * flight.
 */
import { Loader2 } from "lucide-react";
import { useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";

import { priceKey } from "@/components/mapper/inputs/use-inputs";
import { StartError } from "@/components/mapper/start-error";
import { useProject } from "@/components/mapper/workspace/project-context";
import { Button } from "@/components/ui/button";
import { mapperPost } from "@/lib/mapper/api";
import { useResultActions } from "@/lib/mapper/result-actions";
import { useResultsView, type SearchPrice } from "@/lib/mapper/results";
import { jobStage, useJob } from "@/lib/mapper/use-job";

export function InputsFooter() {
  const t = useTranslations("mapperWorkspace");
  const { project } = useProject();
  const { run } = useResultActions(project.id);
  const { data } = useResultsView();
  const runOut = data?.run;

  const price = useQuery({
    queryKey: priceKey(project.id),
    queryFn: () => mapperPost<SearchPrice>(`/projects/${project.id}/search/price`),
  });

  // Live progress of the run job, shown next to the spinner.
  const running = runOut?.status === "running";
  const job = useJob(project.id, running ? (runOut?.job_id ?? null) : null, {});

  const usd = (amount: number) => `$${amount.toFixed(2)}`;

  return (
    <footer className="shrink-0 border-t border-[var(--border)] bg-[var(--card)] px-3 py-2.5">
      {runOut?.inputs_changed && (
        <p className="mb-1.5 text-xs text-[var(--warning,#b45309)]">{t("run.changed")}</p>
      )}
      <div className="flex items-center gap-2">
        <Button className="flex-1" disabled={running || run.isPending} onClick={() => run.mutate()}>
          {running && <Loader2 className="size-4 animate-spin" aria-hidden />}
          {t("run.button")}
        </Button>
        <div className="text-right text-xs text-[var(--muted-foreground)]">
          <p className="font-medium text-[var(--foreground)] tabular-nums">
            {price.data
              ? price.data.usd > 0
                ? t("run.price", { price: usd(price.data.usd) })
                : t("run.priceFree")
              : "…"}
          </p>
          {price.data?.budget_remaining_usd != null && (
            <p className="tabular-nums">
              {t("run.budgetLeft", { amount: usd(price.data.budget_remaining_usd) })}
            </p>
          )}
        </div>
      </div>
      {running && (
        <p aria-live="polite" className="mt-1.5 text-xs text-[var(--muted-foreground)]">
          {t("run.running")}
          {jobStage(job.job) ? `: ${jobStage(job.job)}` : "…"}
        </p>
      )}
      <StartError error={run.error} />
      {runOut?.status === "failed" && (
        <p role="alert" className="mt-1.5 text-xs text-[var(--destructive)]">
          {t("run.failed")}
        </p>
      )}
    </footer>
  );
}
