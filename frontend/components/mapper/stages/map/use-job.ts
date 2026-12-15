"use client";

import * as React from "react";

import { mapperGet } from "@/lib/mapper/api";

/** The fields of a job row the map stage renders (GET /projects/{id}/jobs/{id}). */
export type JobView = {
  id: string;
  kind: string;
  status: string;
  progress: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error: string | null;
};

const TERMINAL = ["done", "failed", "cancelled", "interrupted"];

export const jobStage = (job: JobView | null): string => {
  const progress = job?.progress ?? {};
  const stage = typeof progress.stage === "string" ? progress.stage : "";
  const done = typeof progress.done === "number" ? progress.done : null;
  const total = typeof progress.total === "number" ? progress.total : null;
  if (stage && done !== null && total !== null) return `${stage} (${done}/${total})`;
  return stage;
};

export type JobPoll = {
  job: JobView | null;
  start: (jobId: string) => void;
};

/** Local job poll: POST responses only carry the job id; this polls the job
 * endpoint until it reaches a terminal status. Replaced by the shared
 * frontend/lib/mapper/use-job.ts once that lands. */
export function useJobPoll(projectId: string, onFinished: () => void): JobPoll {
  const [job, setJob] = React.useState<JobView | null>(null);
  const timerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);
  const stoppedRef = React.useRef(false);
  const onFinishedRef = React.useRef(onFinished);
  React.useEffect(() => {
    onFinishedRef.current = onFinished;
  }, [onFinished]);

  const stop = React.useCallback(() => {
    stoppedRef.current = true;
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const start = React.useCallback(
    (jobId: string) => {
      stop();
      stoppedRef.current = false;
      const tick = async () => {
        if (stoppedRef.current) return;
        try {
          const next = await mapperGet<JobView>(`/projects/${projectId}/jobs/${jobId}`);
          setJob(next);
          if (TERMINAL.includes(next.status)) {
            timerRef.current = null;
            if (next.status === "done") onFinishedRef.current();
            return;
          }
        } catch {
          // transient poll errors are ignored; the next tick retries
        }
        timerRef.current = setTimeout(tick, 2000);
      };
      timerRef.current = setTimeout(tick, 800);
    },
    [projectId, stop],
  );

  React.useEffect(() => stop, [stop]);

  return { job, start };
}
