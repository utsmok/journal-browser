"use client";

/**
 * Poll one mapper job (`GET /projects/{pid}/jobs/{job_id}`) every 2 s
 * while it is queued or running, and expose the latest row. When the
 * job reaches `done`, the papers query is invalidated (a finished job
 * may have imported seeds, added candidates, or moved states) and the
 * caller's `onDone` runs. Poll errors are transient; the next tick
 * retries. `cancel` asks the backend to cancel; the row keeps polling
 * until it reports a terminal state.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { mapperGet, mapperPost, type MapperJob } from "@/lib/mapper/api";

export const JOB_TERMINAL_STATES = ["done", "failed", "cancelled", "interrupted"];

const POLL_MS = 2000;

/** Human-readable job progress: the stage name plus "(done/total)" when
 * the row carries both. Empty when the row has no stage yet. */
export const jobStage = (job: MapperJob | null): string => {
  const progress = job?.progress ?? {};
  const stage = typeof progress.stage === "string" ? progress.stage : "";
  const done = typeof progress.done === "number" ? progress.done : null;
  const total = typeof progress.total === "number" ? progress.total : null;
  if (stage && done !== null && total !== null) return `${stage} (${done}/${total})`;
  return stage;
};

export type WatchedJob = {
  job: MapperJob | null;
  running: boolean;
  cancel: () => Promise<void>;
};

export function useJob(
  projectId: string,
  jobId: string | null,
  { onDone }: { onDone?: () => void } = {},
): WatchedJob {
  const queryClient = useQueryClient();
  const [job, setJob] = useState<MapperJob | null>(null);
  const onDoneRef = useRef(onDone);

  useEffect(() => {
    onDoneRef.current = onDone;
  });

  useEffect(() => {
    if (!jobId) {
      setJob(null);
      return;
    }
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      if (stopped) return;
      try {
        const next = await mapperGet<MapperJob>(`/projects/${projectId}/jobs/${jobId}`);
        if (stopped) return;
        setJob(next);
        if (JOB_TERMINAL_STATES.includes(next.status)) {
          if (next.status === "done") {
            void queryClient.invalidateQueries({
              queryKey: ["mapper", "project", projectId, "papers"],
            });
            onDoneRef.current?.();
          }
          return;
        }
      } catch {
        // Transient poll error: keep polling.
      }
      timer = setTimeout(tick, POLL_MS);
    };
    void tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [jobId, projectId, queryClient]);

  const cancel = useCallback(async () => {
    if (!jobId) return;
    try {
      await mapperPost<MapperJob>(`/projects/${projectId}/jobs/${jobId}/cancel`, {});
    } catch {
      // The next poll shows the real state.
    }
  }, [jobId, projectId]);

  const running = jobId !== null && (job === null || !JOB_TERMINAL_STATES.includes(job.status));
  return { job, running, cancel };
}
