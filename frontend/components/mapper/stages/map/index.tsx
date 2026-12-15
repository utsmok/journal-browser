"use client";

import * as React from "react";

import { ClosestWork } from "@/components/mapper/map/closest-work";
import { downloadSvgAsPng, downloadText } from "@/components/mapper/map/downloads";
import { GapMatrix } from "@/components/mapper/map/gap-matrix";
import { InstitutionSection } from "@/components/mapper/map/institution-section";
import { LiteratureMap } from "@/components/mapper/map/literature-map";
import { PaperPanel } from "@/components/mapper/map/paper-panel";
import { buildMatrixSvg } from "@/components/mapper/map/matrix-image";
import { ScaleMap } from "@/components/mapper/map/scale-map";
import type {
  LitFilter,
  MapData,
  Overrides,
  PanelState,
  Paper,
} from "@/components/mapper/map/types";
import {
  SpecEditor,
  type HarvestSummary,
  type MapSpec,
  type Price,
} from "@/components/mapper/stages/map/spec-editor";
import { jobStage, useJobPoll } from "@/components/mapper/stages/map/use-job";
import { useProject } from "@/components/mapper/workspace/project-context";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ApiError, mapperGet, mapperPost, mapperPut } from "@/lib/mapper/api";
import { cn } from "@/lib/utils";

type MapViewOut = {
  spec: MapSpec;
  errors: string[];
  harvest: HarvestSummary;
  map: MapData | null;
  overrides: Overrides;
  price: Price | null;
};

const TABS = [
  ["matrix", "Gap matrix"],
  ["map", "Literature map"],
  ["closest", "Closest work"],
  ["institution", "Institution"],
  ["scale", "Scale map"],
] as const;

type TabId = (typeof TABS)[number][0];

/** The map stage: spec editor with price preview and the harvest/build
 * jobs, then the five map views once map.json exists, with the shared
 * paper panel and the CSV/JSON/PNG/SVG exports. */
export default function Stage() {
  const { project } = useProject();
  const projectId = project.id;

  const [view, setView] = React.useState<MapViewOut | null>(null);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [tab, setTab] = React.useState<TabId>("matrix");
  const [panel, setPanel] = React.useState<PanelState | null>(null);
  const [litFilter, setLitFilter] = React.useState<LitFilter | null>(null);
  const [selectedPaperId, setSelectedPaperId] = React.useState<string | null>(null);
  const [overrides, setOverrides] = React.useState<Overrides>({});

  const load = React.useCallback(async () => {
    try {
      setLoadError(null);
      const data = await mapperGet<MapViewOut>(`/projects/${projectId}/map`);
      setView(data);
      setOverrides(data.overrides ?? {});
    } catch (err) {
      setLoadError(
        err instanceof ApiError
          ? `The map view failed to load (${err.status}).`
          : "The map view failed to load.",
      );
    }
  }, [projectId]);

  React.useEffect(() => {
    void load();
  }, [load]);

  const onJobFinished = React.useCallback(() => {
    void load();
  }, [load]);
  const { job, start } = useJobPoll(projectId, onJobFinished);
  const jobRunning =
    job !== null && !["done", "failed", "cancelled", "interrupted"].includes(job.status);

  const startHarvest = React.useCallback(async () => {
    try {
      const out = await mapperPost<{ job_id: string }>(`/projects/${projectId}/map/harvest`, {});
      start(out.job_id);
    } catch (err) {
      setLoadError(
        err instanceof ApiError && err.status === 400
          ? "Fix the specification problems first."
          : "The harvest could not start.",
      );
    }
  }, [projectId, start]);

  const startBuild = React.useCallback(async () => {
    try {
      const out = await mapperPost<{ job_id: string }>(`/projects/${projectId}/map/build`, {});
      start(out.job_id);
    } catch (err) {
      setLoadError(
        err instanceof ApiError && err.status === 400
          ? "Run the harvest first; it is missing or older than the specification."
          : "The build could not start.",
      );
    }
  }, [projectId, start]);

  const data = view?.map ?? null;
  const papersById = React.useMemo(
    () => new Map((data?.papers ?? []).map((p) => [p.id, p] as const)),
    [data],
  );
  const methodLabels = React.useMemo(
    () => new Map((data?.methods ?? []).map((m) => [m.id, m.label] as const)),
    [data],
  );

  const openCell = React.useCallback(
    (methodId: string, targetId: string, cellKey: string, top: string[], total: number) => {
      setPanel({
        mode: "papers",
        title: `${methodLabels.get(methodId) ?? methodId} × ${targetId}`,
        counts: `${total} papers in OpenAlex, ${top.length} stored`,
        cellKey,
        filterHint: { methodId, targetId, label: "Cell" },
        papers: top.flatMap((id) => {
          const p = papersById.get(id);
          return p ? [p] : [];
        }),
      });
    },
    [methodLabels, papersById],
  );

  const openPaper = React.useCallback(
    (paper: Paper) => {
      if (!data) return;
      const cites = paper.refs.flatMap((id) => {
        const p = papersById.get(id);
        return p ? [p] : [];
      });
      const citedBy = data.papers.filter((p) => p.refs.includes(paper.id));
      setSelectedPaperId(paper.id);
      setPanel({ mode: "paper", paper, cites, citedBy });
    },
    [data, papersById],
  );

  const dismissGap = React.useCallback(
    (cellKey: string, dismissed: boolean) => {
      const next: Overrides = { ...overrides, [cellKey]: { ...overrides[cellKey], dismissed } };
      if (!dismissed && !next[cellKey]?.note) delete next[cellKey];
      setOverrides(next);
      void mapperPut(`/projects/${projectId}/map/overrides`, { overrides: next }).catch(() => {
        // keep the optimistic state; the next reload re-syncs
      });
    },
    [overrides, projectId],
  );

  const exportMatrixImage = React.useCallback(
    async (format: "png" | "svg") => {
      if (!data) return;
      const dismissed = new Set(
        Object.entries(overrides)
          .filter(([, o]) => o.dismissed)
          .map(([key]) => key),
      );
      const svg = buildMatrixSvg(data.methods, data.targets, data.cells, dismissed);
      if (format === "svg") {
        downloadText("map-matrix.svg", svg, "image/svg+xml;charset=utf-8");
      } else {
        try {
          await downloadSvgAsPng(svg, "map-matrix.png");
        } catch {
          // rasterization failed in this browser; the SVG export still works
        }
      }
    },
    [data, overrides],
  );

  if (loadError && view === null) {
    return (
      <div className="space-y-2 text-sm">
        <p className="text-[var(--destructive)]">{loadError}</p>
        <Button variant="outline" size="sm" onClick={() => void load()}>
          Try again
        </Button>
      </div>
    );
  }
  if (view === null) {
    return <p className="text-sm text-[var(--muted-foreground)]">Loading the map…</p>;
  }

  const spec = view.spec;
  const map = view.map;

  return (
    <div className="space-y-4">
      {loadError && <p className="text-sm text-[var(--destructive)]">{loadError}</p>}
      {jobRunning && (
        <Badge variant="secondary">
          {job?.kind === "map-build" ? "Building map" : "Harvesting counts"} —{" "}
          {jobStage(job) || "running"}
        </Badge>
      )}

      {map ? (
        <details
          className="rounded-[var(--radius)] border border-[var(--border)] p-3"
          open={view.errors.length > 0}
        >
          <summary className="cursor-pointer text-sm font-medium">
            Map specification
            {view.errors.length > 0 && (
              <span className="ml-2 text-xs text-[var(--destructive)]">
                {view.errors.length} {view.errors.length === 1 ? "problem" : "problems"}
              </span>
            )}
          </summary>
          <div className="mt-3">
            <SpecEditor
              projectId={projectId}
              spec={spec}
              errors={view.errors}
              price={view.price}
              harvest={view.harvest}
              hasInstitution={map.institution.name !== null}
              onSaved={() => void load()}
              startHarvest={() => void startHarvest()}
              startBuild={() => void startBuild()}
              job={job}
              jobRunning={jobRunning}
            />
          </div>
        </details>
      ) : (
        <section>
          <h2 className="text-sm font-semibold">Map specification</h2>
          <p className="mt-1 max-w-prose text-xs text-[var(--muted-foreground)]">
            Define the approaches and targets of the map, then harvest the counts and build the map.
            The specification saves to the project; the price preview shows the OpenAlex calls a
            harvest makes.
          </p>
          <div className="mt-3">
            <SpecEditor
              projectId={projectId}
              spec={spec}
              errors={view.errors}
              price={view.price}
              harvest={view.harvest}
              hasInstitution={false}
              onSaved={() => void load()}
              startHarvest={() => void startHarvest()}
              startBuild={() => void startBuild()}
              job={job}
              jobRunning={jobRunning}
            />
          </div>
        </section>
      )}

      {map && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] pt-3">
            <div role="tablist" aria-label="Map views" className="flex flex-wrap gap-1">
              {TABS.map(([id, label]) => (
                <Button
                  key={id}
                  role="tab"
                  aria-selected={tab === id}
                  variant={tab === id ? "default" : "ghost"}
                  size="sm"
                  onClick={() => setTab(id)}
                >
                  {label}
                </Button>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <a
                href={`/api/v1/mapper/projects/${projectId}/map/export?format=csv`}
                download
                className="text-xs text-[var(--primary-text)] underline-offset-2 hover:underline"
              >
                Download matrix CSV
              </a>
              <a
                href={`/api/v1/mapper/projects/${projectId}/map/export?format=json`}
                download
                className="text-xs text-[var(--primary-text)] underline-offset-2 hover:underline"
              >
                Download map JSON
              </a>
              <Button
                variant="outline"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => void exportMatrixImage("png")}
              >
                Matrix PNG
              </Button>
              <Button
                variant="outline"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => void exportMatrixImage("svg")}
              >
                Matrix SVG
              </Button>
            </div>
          </div>
          {map.generated_from.spec_changed && (
            <p className="text-xs text-[var(--muted-foreground)]">
              This map was built from an older specification; harvest and build again to refresh it.
            </p>
          )}

          <div role="tabpanel" className={cn("min-w-0")}>
            {tab === "matrix" && (
              <GapMatrix
                methods={map.methods}
                targets={map.targets}
                cells={map.cells}
                overrides={overrides}
                rules={map.meta.calibration.rules}
                gapPapers={spec.calibration?.gap_papers ?? 5}
                hasInstitution={map.institution.name !== null}
                onOpenCell={(method, target, cell) =>
                  openCell(method.id, target.id, cell.key, cell.top, cell.total)
                }
                onFilterMap={(methodId, targetId) => {
                  const filter: LitFilter = {};
                  if (methodId !== undefined) filter.methodId = methodId;
                  if (targetId !== undefined) filter.targetId = targetId;
                  const label = [
                    methodId ? (methodLabels.get(methodId) ?? methodId) : null,
                    targetId
                      ? (map.targets.find((t) => t.id === targetId)?.label ?? targetId)
                      : null,
                  ]
                    .filter(Boolean)
                    .join(", ");
                  filter.label = label ? `Filtered: ${label}` : "Filtered";
                  setLitFilter(filter);
                  setTab("map");
                }}
              />
            )}
            {tab === "map" && (
              <LiteratureMap
                data={map}
                externalFilter={litFilter}
                selectedPaperId={selectedPaperId}
                onClearExternalFilter={() => setLitFilter(null)}
                onOpenPaper={openPaper}
              />
            )}
            {tab === "closest" && (
              <ClosestWork
                data={map}
                papersById={papersById}
                onOpen={setPanel}
                onOpenPaper={openPaper}
              />
            )}
            {tab === "institution" && (
              <InstitutionSection data={map} papersById={papersById} onOpen={setPanel} />
            )}
            {tab === "scale" && (
              <ScaleMap
                methods={map.methods}
                onFilterMap={(methodId) => {
                  setLitFilter({
                    methodId,
                    label: `Approach: ${methodLabels.get(methodId) ?? methodId}`,
                  });
                  setTab("map");
                }}
              />
            )}
          </div>
        </>
      )}

      <PaperPanel
        state={panel}
        methods={map?.methods ?? []}
        targets={map?.targets ?? []}
        allPapersById={papersById}
        onClose={() => setPanel(null)}
        onOpenPaper={openPaper}
        onFilterMap={(filter) => {
          setLitFilter(filter);
          setTab("map");
        }}
        onDismissGap={dismissGap}
      />
    </div>
  );
}
