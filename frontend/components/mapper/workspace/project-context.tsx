"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";

import type { MapperPaper, MapperProject } from "@/lib/mapper/api";

export const STAGES = ["seeds", "explore", "vocabulary", "query", "screen", "map"] as const;

export type StageId = (typeof STAGES)[number];

/** What the inspector shows: one paper, vocabulary term, or query clause. */
export type Selection = { kind: "paper" | "term" | "clause"; id: string };

type ProjectContextValue = {
  project: MapperProject;
  papers: MapperPaper[];
  selected: Selection | null;
  select: (selection: Selection | null) => void;
  stage: StageId;
  setStage: (stage: StageId) => void;
};

const ProjectContext = React.createContext<ProjectContextValue | null>(null);

export function useProject(): ProjectContextValue {
  const value = React.useContext(ProjectContext);
  if (!value) throw new Error("useProject outside of a ProjectProvider");
  return value;
}

/** The stage of a workspace URL; unknown or missing ?stage= values fall back
 * to the first stage. */
export function stageFromSearch(search: string | null): StageId {
  return STAGES.find((stage) => stage === search) ?? STAGES[0];
}

export function ProjectProvider({
  project,
  papers,
  children,
}: {
  project: MapperProject;
  papers: MapperPaper[];
  children: React.ReactNode;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [selected, setSelected] = React.useState<Selection | null>(null);
  const stage = stageFromSearch(searchParams.get("stage"));

  const setStage = React.useCallback(
    (next: StageId) => {
      const params = new URLSearchParams(searchParams);
      params.set("stage", next);
      router.push(`${pathname}?${params}`, { scroll: false });
    },
    [router, pathname, searchParams],
  );

  const value = React.useMemo(
    () => ({
      project,
      papers,
      selected,
      select: setSelected,
      stage,
      setStage,
    }),
    [project, papers, selected, stage, setStage],
  );
  return <ProjectContext.Provider value={value}>{children}</ProjectContext.Provider>;
}
