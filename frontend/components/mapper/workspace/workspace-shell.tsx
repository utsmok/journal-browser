"use client";

/**
 * Shell of the search workspace (docs/dev/lit-wizard/REVAMP.md): one
 * header, the Results | Screen | Search string | Gap map tabs (the tab
 * lives in the ?tab= URL parameter), and the three-column Results tab.
 */
import Link from "next/link";
import * as React from "react";
import { useTranslations } from "next-intl";

import { DetailsPanel } from "@/components/mapper/details";
import { InputsPanel } from "@/components/mapper/inputs";
import ResultsPane from "@/components/mapper/results";
import MapStage from "@/components/mapper/stages/map";
import ScreenStage from "@/components/mapper/stages/screen";
import { BottomBar } from "@/components/mapper/workspace/bottom-bar";
import { ProjectSettingsDialog } from "@/components/mapper/workspace/project-settings-dialog";
import { SearchStringTab } from "@/components/mapper/workspace/search-string";
import { openMapperKeysDialog } from "@/lib/mapper/api";
import { TABS, useProject, type TabId } from "@/components/mapper/workspace/project-context";
import { ResultsViewProvider, useResultsView } from "@/lib/mapper/results";
import { Button } from "@/components/ui/button";

const TAB_LABELS: Record<TabId, string> = {
  results: "workspaceTab.results",
  screen: "workspaceTab.screen",
  query: "workspaceTab.query",
  map: "workspaceTab.map",
};

export function WorkspaceShell() {
  const t = useTranslations("mapperWorkspace");
  const { project, tab, setTab } = useProject();
  const [settingsOpen, setSettingsOpen] = React.useState(false);

  return (
    <ResultsViewProvider projectId={project.id}>
      <div className="flex min-h-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-3 border-b border-[var(--border)] bg-[var(--card)] px-3">
          <Link
            href="/mapper"
            className="text-sm text-[var(--muted-foreground)] underline-offset-4 hover:text-[var(--foreground)] hover:underline"
          >
            {t("header.back")}
          </Link>
          <h1 className="min-w-0 truncate text-sm font-semibold">{project.name}</h1>
          <div className="ml-auto flex items-center gap-1.5">
            <Button variant="ghost" size="sm" onClick={() => setSettingsOpen(true)}>
              {t("header.settings")}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => openMapperKeysDialog()}>
              {t("header.keys")}
            </Button>
          </div>
        </header>
        <div
          role="tablist"
          aria-label={t("workspaceTab.label")}
          className="flex shrink-0 gap-1 border-b border-[var(--border)] bg-[var(--card)] px-3"
        >
          {TABS.map((id) => (
            <button
              key={id}
              type="button"
              role="tab"
              id={`tab-${id}`}
              aria-selected={id === tab}
              aria-controls={`panel-${id}`}
              onClick={() => setTab(id)}
              className={`-mb-px border-b-2 px-3 py-2 text-sm ${
                id === tab
                  ? "border-[var(--primary-text,#334155)] font-medium text-[var(--foreground)]"
                  : "border-transparent text-[var(--muted-foreground)] hover:text-[var(--foreground)]"
              }`}
            >
              {t(TAB_LABELS[id])}
            </button>
          ))}
        </div>
        <TabPanel tab={tab} setTab={setTab} />
        <BottomBar projectId={project.id} />
        <ProjectSettingsDialog
          project={project}
          open={settingsOpen}
          onClose={() => setSettingsOpen(false)}
        />
      </div>
    </ResultsViewProvider>
  );
}

function TabPanel({ tab, setTab }: { tab: TabId; setTab: (tab: TabId) => void }) {
  const focused = useResultsView().focused;

  if (tab === "results") {
    return (
      <div
        role="tabpanel"
        aria-labelledby={`tab-${tab}`}
        className="flex min-h-0 min-w-0 flex-1"
        id={`panel-${tab}`}
      >
        <InputsPanel onEditSearchString={() => setTab("query")} />
        <div className="min-w-0 flex-1 overflow-hidden">
          <ResultsPane />
        </div>
        {focused !== null && <DetailsPanel />}
      </div>
    );
  }
  return (
    <div
      role="tabpanel"
      aria-labelledby={`tab-${tab}`}
      className="min-h-0 flex-1 overflow-y-auto"
      id={`panel-${tab}`}
    >
      {tab === "screen" && <ScreenStage />}
      {tab === "query" && <SearchStringTab />}
      {tab === "map" && <MapStage />}
    </div>
  );
}
