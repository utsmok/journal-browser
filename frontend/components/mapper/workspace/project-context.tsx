"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import * as React from "react";

import type { MapperPaper, MapperProject } from "@/lib/mapper/api";

/** Tabs of the search workspace; the Results tab is the default. */
export const TABS = ["results", "screen", "query", "map"] as const;

export type TabId = (typeof TABS)[number];

/** The price of the paid action the current tab offers; tabs publish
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
 * workspace. Tabs publish through useNextAction(). */
export function NextActionProvider({ children }: { children: React.ReactNode }) {
  const [price, setPrice] = React.useState<NextAction | null>(null);
  const value = React.useMemo(() => ({ price, publish: setPrice }), [price]);
  return <NextActionContext.Provider value={value}>{children}</NextActionContext.Provider>;
}

/** The next paid action's price. Only the bottom bar reads it; tabs
 * publish through the same context, so a price change re-renders them
 * and the bar, not the whole workspace. */
export function useNextAction(): NextActionValue {
  return React.useContext(NextActionContext);
}

type ProjectContextValue = {
  project: MapperProject;
  papers: MapperPaper[];
  tab: TabId;
  setTab: (tab: TabId) => void;
};

const ProjectContext = React.createContext<ProjectContextValue | null>(null);

export function useProject(): ProjectContextValue {
  const value = React.useContext(ProjectContext);
  if (!value) throw new Error("useProject outside of a ProjectProvider");
  return value;
}

/** The tab of a workspace URL; unknown or missing ?tab= values fall back
 * to the Results tab. */
export function tabFromSearch(search: string | null): TabId {
  return TABS.find((tab) => tab === search) ?? TABS[0];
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
  const tab = tabFromSearch(searchParams.get("tab"));

  const setTab = React.useCallback(
    (next: TabId) => {
      const params = new URLSearchParams(searchParams);
      params.set("tab", next);
      router.push(`${pathname}?${params}`, { scroll: false });
    },
    [router, pathname, searchParams],
  );

  const value = React.useMemo(
    () => ({ project, papers, tab, setTab }),
    [project, papers, tab, setTab],
  );

  return (
    <NextActionProvider>
      <ProjectContext.Provider value={value}>{children}</ProjectContext.Provider>
    </NextActionProvider>
  );
}
