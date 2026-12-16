"use client";

/**
 * Mutations of the search workspace. Every one refreshes the results
 * and the papers queries when it settles; a started run makes the
 * results query poll until the run finishes.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { mapperPost, type MapperPaperState } from "@/lib/mapper/api";
import { resultsKey } from "@/lib/mapper/results";

type Job = { job_id: string };

export function useResultActions(projectId: string) {
  const queryClient = useQueryClient();
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: resultsKey(projectId) });
    void queryClient.invalidateQueries({ queryKey: ["mapper", "project", projectId, "papers"] });
  };

  /** Start a run with the stored inputs (the Update results button). */
  const run = useMutation({
    mutationFn: () => mapperPost<Job>(`/projects/${projectId}/search`, {}),
    onSettled: refresh,
  });

  /** Set one state on many papers: core = use as seed, included = keep. */
  const setState = useMutation({
    mutationFn: ({ workIds, state }: { workIds: number[]; state: MapperPaperState }) =>
      mapperPost<{ updated: number }>(`/projects/${projectId}/papers/bulk`, {
        work_ids: workIds,
        state,
      }),
    onSettled: refresh,
  });

  /** Add the references or the citing works of these papers, then run. */
  const expand = useMutation({
    mutationFn: ({
      workIds,
      direction,
    }: {
      workIds: number[];
      direction: "references" | "citing";
    }) =>
      mapperPost<Job>(`/projects/${projectId}/search/expand`, {
        work_ids: workIds,
        direction,
      }),
    onSettled: refresh,
  });

  return { run, setState, expand };
}
