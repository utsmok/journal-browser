"use client";

import Link from "next/link";
import { PanelRightClose, PanelRightOpen, Settings } from "lucide-react";
import { useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";
import * as React from "react";

import Inspector from "@/components/mapper/inspector";
import ExploreStage from "@/components/mapper/stages/explore";
import MapStage from "@/components/mapper/stages/map";
import QueryStage from "@/components/mapper/stages/query";
import ScreenStage from "@/components/mapper/stages/screen";
import SeedsStage from "@/components/mapper/stages/seeds";
import VocabularyStage from "@/components/mapper/stages/vocabulary";
import { BottomBar } from "@/components/mapper/workspace/bottom-bar";
import { ProjectSettingsDialog } from "@/components/mapper/workspace/project-settings-dialog";
import { openMapperKeysDialog, mapperGet, type MapperStaleness } from "@/lib/mapper/api";
import { STAGES, useProject, type StageId } from "@/components/mapper/workspace/project-context";
import { Button } from "@/components/ui/button";

/** Full-height three-column shell: stage rail, current stage, collapsible
 * inspector, with the usage bottom bar underneath. */
export function WorkspaceShell() {
  const t = useTranslations("mapper");
  const { project, papers, stage, setStage } = useProject();
  const [inspectorOpen, setInspectorOpen] = React.useState(true);
  const [settingsOpen, setSettingsOpen] = React.useState(false);

  const staleness = useQuery({
    queryKey: ["mapper", "project", project.id, "staleness"],
    queryFn: ({ signal }) =>
      mapperGet<MapperStaleness>(`/projects/${project.id}/staleness`, undefined, signal),
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });

  const counts = React.useMemo(() => {
    const by = (state: string) => papers.filter((paper) => paper.state === state).length;
    const concepts = project.vocabulary["concepts"];
    const clauses = project.query_tree["clauses"];
    return {
      core: by("core"),
      included: by("included"),
      candidates: by("candidate"),
      excluded: by("excluded"),
      concepts: Array.isArray(concepts) ? concepts.length : 0,
      clauses: Array.isArray(clauses) ? clauses.length : 0,
      mapReady: Object.keys(project.map_spec ?? {}).length > 0,
    };
  }, [papers, project]);

  /** Stage results the design marks out of date instead of deleting: the
   * screening queue depends on the harvest, the map on spec, institution
   * and harvest. A stale stage shows the reason instead of its count. */
  const staleReason = (id: StageId): string | null => {
    const result =
      id === "screen" ? staleness.data?.harvest : id === "map" ? staleness.data?.map : undefined;
    if (!result?.stale) return null;
    const reason = result.reasons[0] ?? "";
    return t("status.outOfDate", { reason: t(`status.staleReason.${reason}`) });
  };

  const statusLine = (stage: StageId): string => {
    const stale = staleReason(stage);
    if (stale) return stale;
    switch (stage) {
      case "seeds":
        return t("status.core", { count: counts.core });
      case "explore":
        return t("status.included", { count: counts.included });
      case "vocabulary":
        return t("status.concepts", { count: counts.concepts });
      case "query":
        return t("status.clauses", { count: counts.clauses });
      case "screen":
        return t("status.candidates", { count: counts.candidates });
      case "map":
        return counts.mapReady ? t("status.mapReady") : t("status.mapEmpty");
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1">
        <nav
          aria-label={t("projects.heading")}
          className="flex w-55 shrink-0 flex-col gap-1 overflow-y-auto border-r border-[var(--border)] bg-[var(--card)] px-2 py-3"
        >
          <Link
            href="/mapper"
            className="px-2 pb-2 text-sm text-[var(--muted-foreground)] underline-offset-4 hover:text-[var(--foreground)] hover:underline"
          >
            {t("projects.back")}
          </Link>
          <p className="truncate px-2 pb-1 text-sm font-semibold">{project.name}</p>
          <button
            type="button"
            onClick={() => setSettingsOpen(true)}
            className="mb-1 inline-flex items-center gap-1.5 rounded-[var(--radius)] px-2 py-1 text-xs text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
          >
            <Settings className="size-3.5" aria-hidden />
            {t("workspace.settings")}
          </button>
          {STAGES.map((id, index) => (
            <button
              key={id}
              type="button"
              onClick={() => setStage(id)}
              aria-current={id === stage ? "true" : undefined}
              className={`rounded-[var(--radius)] px-2 py-1.5 text-left text-sm ${
                id === stage
                  ? "bg-[var(--brand-tint-bg)] font-medium text-[var(--foreground)]"
                  : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]"
              }`}
            >
              <span className="block">
                {index + 1}. {t(`stages.${id}`)}
              </span>
              <span
                className={`block text-xs ${
                  staleReason(id)
                    ? "text-[var(--warning,#b45309)]"
                    : "text-[var(--muted-foreground)]"
                }`}
              >
                {statusLine(id)}
              </span>
            </button>
          ))}
          <div className="mt-auto px-2 pt-3">
            <Button
              size="sm"
              variant="outline"
              className="w-full"
              onClick={() => openMapperKeysDialog()}
            >
              {t("workspace.keys")}
            </Button>
          </div>
        </nav>
        <div className="min-w-0 flex-1 overflow-y-auto px-4 py-4">
          {/* The stage components replace these placeholder renders slice by
              slice; the stage id in the URL stays the navigation source. */}
          <StageView stage={stage} />
        </div>
        {inspectorOpen ? (
          <aside
            aria-label={t("workspace.inspector")}
            className="flex w-90 shrink-0 flex-col overflow-y-auto border-l border-[var(--border)] bg-[var(--card)]"
          >
            <div className="flex items-center justify-between border-b border-[var(--border)] px-3 py-2">
              <h2 className="text-sm font-semibold">{t("workspace.inspector")}</h2>
              <button
                type="button"
                onClick={() => setInspectorOpen(false)}
                aria-label={t("workspace.hideInspector")}
                className="rounded-[var(--radius)] p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
              >
                <PanelRightClose className="size-4" aria-hidden />
              </button>
            </div>
            <div className="px-3 py-3">
              <Inspector />
            </div>
          </aside>
        ) : (
          <div className="flex shrink-0 items-start border-l border-[var(--border)] bg-[var(--card)] py-2">
            <button
              type="button"
              onClick={() => setInspectorOpen(true)}
              aria-label={t("workspace.showInspector")}
              className="mx-1 rounded-[var(--radius)] p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
            >
              <PanelRightOpen className="size-4" aria-hidden />
            </button>
          </div>
        )}
      </div>
      <BottomBar projectId={project.id} />
      <ProjectSettingsDialog
        project={project}
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
      />
    </div>
  );
}

function StageView({ stage }: { stage: StageId }) {
  switch (stage) {
    case "seeds":
      return <SeedsStage />;
    case "explore":
      return <ExploreStage />;
    case "vocabulary":
      return <VocabularyStage />;
    case "query":
      return <QueryStage />;
    case "screen":
      return <ScreenStage />;
    case "map":
      return <MapStage />;
  }
}
