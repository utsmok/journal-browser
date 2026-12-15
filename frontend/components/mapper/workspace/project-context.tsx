"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";

import type { MapperPaper, MapperProject } from "@/lib/mapper/api";

export const STAGES = ["seeds", "explore", "vocabulary", "query", "screen", "map"] as const;

export type StageId = (typeof STAGES)[number];

/** What the inspector shows: one paper, vocabulary term, or query clause. */
export type Selection = { kind: "paper" | "term" | "clause"; id: string };

/** The price of the paid action the current stage offers; stages publish
 * it with useNextAction().publish and clear it with publish(null). */
export type NextAction = {
  label: string;
  usd: number;
  calls: Record<string, number>;
  pages?: number;
};

type NextActionValue = {
  price: NextAction | null;
  publish: (price: NextAction | null) => void;
};

const NextActionContext = React.createContext<NextActionValue>({
  price: null,
  publish: () => {},
});

/** Holds the published price; ProjectProvider mounts it around the whole
 * workspace. Stages publish through useNextAction(). */
export function NextActionProvider({ children }: { children: React.ReactNode }) {
  const [price, setPrice] = React.useState<NextAction | null>(null);
  const value = React.useMemo(() => ({ price, publish: setPrice }), [price]);
  return <NextActionContext.Provider value={value}>{children}</NextActionContext.Provider>;
}

/** The next paid action's price. Only the bottom bar reads it; stages
 * publish through the same context, so a price change re-renders them
 * and the bar, not the whole workspace. */
export function useNextAction(): NextActionValue {
  return React.useContext(NextActionContext);
}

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

  return (
    <NextActionProvider>
      <ProjectContext.Provider value={value}>{children}</ProjectContext.Provider>
    </NextActionProvider>
  );
}
