"use client";

import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ApiError, mapperGet, mapperPost } from "@/lib/mapper/api";
import type { HarvestOut, PriceOut } from "@/lib/mapper/query-api";

/** Harvest controls: price estimate first, then the run, with progress
and the summary of the last run. */
export function QueryHarvest({
  projectId,
  latest,
  total,
  disabled,
  onStarted,
}: {
  projectId: string;
  latest: HarvestOut | null;
  total: number | null;
  disabled?: boolean;
  onStarted: (jobId: string) => void;
}) {
  const [price, setPrice] = useState<PriceOut | null>(null);
  const [busy, setBusy] = useState<"price" | "start" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const estimate = async () => {
    setBusy("price");
    setError(null);
    try {
      const data = await mapperPost<PriceOut>(`/projects/${projectId}/query/price`, {
        action: "harvest",
        total: total ?? undefined,
      });
      setPrice(data);
    } catch {
      setError("Could not estimate the cost.");
    } finally {
      setBusy(null);
    }
  };

  const start = async () => {
    setBusy("start");
    setError(null);
    try {
      const { job_id } = await mapperPost<{ job_id: string }>(
        `/projects/${projectId}/harvest/start`,
        {},
      );
      onStarted(job_id);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 402
          ? "The server OpenAlex budget is used up for today; add your own key."
          : "The harvest could not start.",
      );
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="outline" size="sm" disabled={disabled || busy !== null} onClick={estimate}>
          Estimate cost
        </Button>
        {price && (
          <span className="text-[var(--muted-foreground)]">
            ${price.usd.toFixed(4)} (
            {Object.entries(price.calls)
              .map(([cls, n]) => `${n} ${cls}`)
              .join(", ")}
            {price.pages ? `, ${price.pages} pages` : ""})
          </span>
        )}
        <Button
          size="sm"
          disabled={disabled || busy !== null}
          onClick={start}
          title={price ? undefined : "Check the cost first"}
        >
          Run harvest
        </Button>
      </div>
      {error && <p className="text-[var(--destructive)]">{error}</p>}
      {latest && (
        <div className="rounded-[var(--radius)] border border-[var(--border)] p-3">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="font-medium">Last harvest</h4>
            <Badge variant="secondary">round {latest.round}</Badge>
          </div>
          <p className="mt-1 text-[var(--muted-foreground)]">
            {latest.fetched.toLocaleString()} of {latest.total.toLocaleString()} works fetched,{" "}
            {latest.added.toLocaleString()} new candidates.
          </p>
        </div>
      )}
    </div>
  );
}

/** The fields of a job row the stage renders. */
export type JobView = {
  id: string;
  status: string;
  progress: Record<string, unknown>;
  error: string | null;
};

/** Poll a harvest job until it finishes. Returns a stop function. */
export function pollJob(
  projectId: string,
  jobId: string,
  onUpdate: (job: JobView) => void,
  intervalMs = 2000,
): () => void {
  let stopped = false;
  const tick = async () => {
    if (stopped) return;
    try {
      const job = await mapperGet<JobView>(`/projects/${projectId}/jobs/${jobId}`);
      onUpdate(job);
      if (["done", "failed", "cancelled", "interrupted"].includes(job.status)) return;
    } catch {
      // transient poll errors are ignored; the next tick retries
    }
    setTimeout(tick, intervalMs);
  };
  setTimeout(tick, intervalMs);
  return () => {
    stopped = true;
  };
}
