"use client";

/**
 * Shared input-panel plumbing: the query keys every input change
 * invalidates (project, ranked results, price estimate) and the
 * settings PATCH that merges one key into the stored settings JSONB.
 */
import { useQueryClient } from "@tanstack/react-query";
import * as React from "react";

import { useProject } from "@/components/mapper/workspace/project-context";
import { mapperPatch } from "@/lib/mapper/api";
import { resultsKey } from "@/lib/mapper/results";

export const priceKey = (projectId: string) =>
  ["mapper", "project", projectId, "search-price"] as const;

/** Invalidates everything that depends on the inputs: the project
 * (so scope editors re-read), the ranked results (so the run's
 * "inputs changed" flag refreshes) and the price estimate. */
export function useInvalidateInputs() {
  const { project } = useProject();
  const queryClient = useQueryClient();
  return React.useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: ["mapper", "project", project.id] });
    void queryClient.invalidateQueries({ queryKey: resultsKey(project.id) });
    void queryClient.invalidateQueries({ queryKey: priceKey(project.id) });
  }, [project.id, queryClient]);
}

/** PATCH one value into project.settings without dropping the others. */
export function useSettingsPatch() {
  const { project } = useProject();
  const invalidate = useInvalidateInputs();
  return React.useCallback(
    async (patch: Record<string, unknown>) => {
      await mapperPatch(`/projects/${project.id}`, {
        settings: { ...project.settings, ...patch },
      });
      invalidate();
    },
    [project.id, project.settings, invalidate],
  );
}
