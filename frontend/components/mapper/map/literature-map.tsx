"use client";

import * as React from "react";

import { Segmented } from "@/components/mapper/map/segmented";
import { ABSTRACTION_COLOR } from "@/components/mapper/map/colors";
import type { LitFilter, MapData, Paper } from "@/components/mapper/map/types";
import { TOPIC_SCHEME_LABELS } from "@/lib/mapper/vocabulary-api";
import {
  effectiveClusters,
  mergedTarget,
  type ClusterCuration,
  type Curation,
} from "@/lib/mapper/curation";
import { EyeOff, Merge, Pencil, Undo2 } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { formatInt } from "@/lib/format";
import { cn } from "@/lib/utils";

const W = 960;
const H = 640;
const MARGIN = { top: 20, right: 20, bottom: 38, left: 56 };
const PW = W - MARGIN.left - MARGIN.right;
const PH = H - MARGIN.top - MARGIN.bottom;
const PAGE_SIZE = 25;

const LAYOUT_OPTIONS: { value: "topics" | "timeline"; label: string }[] = [
  { value: "topics", label: "Topics" },
  { value: "timeline", label: "Timeline" },
];

const COLOR_BY_OPTIONS: { value: "cluster" | "approach" | "year"; label: string }[] = [
  { value: "cluster", label: "Topic" },
  { value: "approach", label: "Approach" },
  { value: "year", label: "Year" },
];

const VIEW_OPTIONS: { value: "map" | "list"; label: string }[] = [
  { value: "map", label: "Map" },
  { value: "list", label: "List" },
];

type Layout = (typeof LAYOUT_OPTIONS)[number]["value"];
type ColorBy = (typeof COLOR_BY_OPTIONS)[number]["value"];
type ViewMode = (typeof VIEW_OPTIONS)[number]["value"];

const NOISE_COLOR = "#94a3b8";
const radius = (cites: number) => Math.min(9, Math.max(2.2, Math.sqrt(cites)));

const chipBtnClass =
  "flex size-6 cursor-pointer items-center justify-center rounded-full text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]";

const selectClass =
  "h-11 rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-2 py-2 text-base focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[1024px]:h-10 min-[1024px]:text-sm";

function placeClusterLabels(
  clusters: { id: number; label: string; x: number; y: number; n: number }[],
): { c: { id: number; label: string; x: number; y: number; n: number }; lx: number; ly: number }[] {
  const placed = clusters.map((c) => ({
    c,
    lx: Math.max(MARGIN.left + 80, Math.min(W - MARGIN.right - 80, MARGIN.left + c.x * PW)),
    ly: Math.max(MARGIN.top + 16, Math.min(H - MARGIN.bottom - 18, MARGIN.top + c.y * PH)),
    hw: Math.min(115, c.label.length * 3.1 + 18),
    hh: 10,
  }));
  // Deterministic label repulsion so cluster names do not overlap each other.
  for (let iter = 0; iter < 35; iter++) {
    for (let i = 0; i < placed.length; i++) {
      for (let j = i + 1; j < placed.length; j++) {
        const a = placed[i];
        const b = placed[j];
        const dx = a.lx - b.lx;
        const dy = a.ly - b.ly;
        const ox = a.hw + b.hw - Math.abs(dx);
        const oy = a.hh + b.hh - Math.abs(dy);
        if (ox > 0 && oy > 0) {
          if (oy < ox) {
            const shift = (oy / 2 + 1) * (dy >= 0 ? 1 : -1);
            a.ly = Math.max(MARGIN.top + 12, Math.min(H - MARGIN.bottom - 18, a.ly + shift));
            b.ly = Math.max(MARGIN.top + 12, Math.min(H - MARGIN.bottom - 18, b.ly - shift));
          } else {
            const shift = (ox / 4 + 1) * (dx >= 0 ? 1 : -1);
            a.lx = Math.max(MARGIN.left + 70, Math.min(W - MARGIN.right - 70, a.lx + shift));
            b.lx = Math.max(MARGIN.left + 70, Math.min(W - MARGIN.right - 70, b.lx - shift));
          }
        }
      }
    }
  }
  return placed.map(({ c, lx, ly }) => ({ c, lx, ly }));
}

function yearColor(year: number, minY: number, maxY: number): string {
  const t = Math.max(0, Math.min(1, (year - minY) / Math.max(1, maxY - minY)));
  // Single-hue blue ramp from light slate-blue to deep navy.
  const light = 74 - t * 44;
  return `hsl(206 72% ${Math.round(light)}%)`;
}

/** Scatter of papers by topic similarity or log-citations timeline, with
 * zoom/pan, approach/year coloring, citation neighborhoods, and a paginated
 * list. Cluster renames, hides and merges, the cluster topic panel and the
 * browser UMAP re-layout persist through the project curation. */
export function LiteratureMap({
  data,
  externalFilter,
  selectedPaperId,
  onClearExternalFilter,
  onOpenPaper,
  curation,
  onCuration,
}: {
  data: MapData;
  externalFilter: LitFilter | null;
  selectedPaperId: string | null;
  onClearExternalFilter: () => void;
  onOpenPaper: (paper: Paper) => void;
  curation: Curation;
  onCuration: (next: Curation) => void;
}) {
  const [query, setQuery] = React.useState("");
  const [onlyInst, setOnlyInst] = React.useState(false);
  const [methodId, setMethodId] = React.useState("all");
  const [targetId, setTargetId] = React.useState("all");
  const [layout, setLayout] = React.useState<Layout>("topics");
  const [colorBy, setColorBy] = React.useState<ColorBy>("cluster");
  const [viewMode, setViewMode] = React.useState<ViewMode>("map");
  const [showLabels, setShowLabels] = React.useState(true);
  const [cluster, setCluster] = React.useState<number | null>(null);
  const [showNoise, setShowNoise] = React.useState(false);
  const [hovered, setHovered] = React.useState<Paper | null>(null);
  const [selected, setSelected] = React.useState<Paper | null>(null);
  const [page, setPage] = React.useState(0);
  const [sortBy, setSortBy] = React.useState<"cites" | "year">("cites");
  const [editingCluster, setEditingCluster] = React.useState<number | null>(null);
  const [renameDraft, setRenameDraft] = React.useState("");
  const [mergeSource, setMergeSource] = React.useState<number | null>(null);
  // Browser UMAP re-layout over the stored 2D projection of the papers that
  // remain after hiding or merging; null until the user rearranges.
  const [customPositions, setCustomPositions] = React.useState<Map<
    string,
    { x: number; y: number }
  > | null>(null);
  const [layoutBusy, setLayoutBusy] = React.useState(false);

  const posOf = React.useCallback(
    (p: Paper) => customPositions?.get(p.id) ?? { x: p.x, y: p.y },
    [customPositions],
  );
  const positionedPapers = React.useMemo(
    () => (customPositions ? data.papers.map((p) => ({ ...p, ...posOf(p) })) : data.papers),
    [data.papers, customPositions, posOf],
  );
  // Clusters after curation: renames applied, merges folded, centroids as
  // medians over the current member positions.
  const effective = React.useMemo(
    () => effectiveClusters(data.clusters, positionedPapers, curation),
    [data.clusters, positionedPapers, curation],
  );
  const effById = React.useMemo(
    () => new Map(effective.map((c) => [c.id, c] as const)),
    [effective],
  );

  // Zoom / pan state in SVG coordinate space.
  const [zoom, setZoom] = React.useState(1);
  const [pan, setPan] = React.useState<{ x: number; y: number }>({ x: 0, y: 0 });
  const dragRef = React.useRef<{
    startX: number;
    startY: number;
    origPanX: number;
    origPanY: number;
    moved: boolean;
  } | null>(null);

  const hasInst = data.institution.name !== null;

  const [minYear, maxYear] = React.useMemo(() => {
    let min = Infinity;
    let max = -Infinity;
    for (const p of data.papers) {
      if (p.year !== null && p.year < min) min = p.year;
      if (p.year !== null && p.year > max) max = p.year;
    }
    return [Number.isFinite(min) ? min : 1975, Number.isFinite(max) ? max : 2026];
  }, [data]);
  const [minY, setMinY] = React.useState(String(minYear));
  const [maxY, setMaxY] = React.useState(String(maxYear));
  const yMin = Number(minY) || minYear;
  const yMax = Number(maxY) || maxYear;

  const byId = React.useMemo(() => new Map(data.papers.map((p) => [p.id, p] as const)), [data]);
  const methodAbstraction = React.useMemo(
    () => new Map(data.methods.map((m) => [m.id, m.abstraction] as const)),
    [data],
  );
  const noiseCount = React.useMemo(
    () => effective.reduce((sum, c) => sum + (c.noise ? c.n : 0), 0),
    [effective],
  );
  // Spread hues over the topical clusters only and alternate lightness so neighbours in
  // hue still differ; noise clusters stay grey.
  const clusterColors = React.useMemo(() => {
    const kept = data.clusters.filter((c) => !c.noise);
    return new Map(
      kept.map(
        (c, i) =>
          [c.id, `hsl(${Math.round((i * 360) / kept.length)} 60% ${i % 2 ? 36 : 50}%)`] as const,
      ),
    );
  }, [data.clusters]);
  const clusterColor = (id: number) => clusterColors.get(id) ?? NOISE_COLOR;
  const clusterLabels = React.useMemo(
    () => placeClusterLabels(effective.filter((c) => !c.hidden && (showNoise || !c.noise))),
    [effective, showNoise],
  );

  React.useEffect(() => {
    if (!externalFilter) return;
    if (externalFilter.methodId !== undefined) setMethodId(externalFilter.methodId || "all");
    if (externalFilter.targetId !== undefined) setTargetId(externalFilter.targetId || "all");
    if (externalFilter.onlyInst !== undefined) setOnlyInst(externalFilter.onlyInst);
    if (externalFilter.selectedPaperId) {
      const p = byId.get(externalFilter.selectedPaperId);
      if (p) {
        setSelected(p);
        if (effById.get(mergedTarget(p.cluster, curation))?.noise) setShowNoise(true);
      }
    }
    setCluster(null);
    setPage(0);
  }, [externalFilter, byId, effById, curation]);

  React.useEffect(() => {
    if (selectedPaperId) {
      const p = byId.get(selectedPaperId);
      if (p) {
        setSelected(p);
        if (effById.get(mergedTarget(p.cluster, curation))?.noise) setShowNoise(true);
      }
    }
  }, [selectedPaperId, byId, effById, curation]);

  const ql = query.trim().toLowerCase();
  const matchesQuery = React.useCallback(
    (p: Paper) =>
      ql === "" ||
      p.title.toLowerCase().includes(ql) ||
      p.authors.toLowerCase().includes(ql) ||
      (p.venue ?? "").toLowerCase().includes(ql),
    [ql],
  );

  const visible = React.useMemo(
    () =>
      data.papers.filter((p) => {
        const eff = effById.get(mergedTarget(p.cluster, curation));
        return (
          eff !== undefined &&
          !eff.hidden &&
          (!onlyInst || p.inst) &&
          (methodId === "all" || p.methods.includes(methodId)) &&
          (targetId === "all" || p.targets.includes(targetId)) &&
          (cluster === null || eff.id === cluster) &&
          (showNoise || cluster === eff.id || !eff.noise) &&
          p.year !== null &&
          p.year >= yMin &&
          p.year <= yMax
        );
      }),
    [data, effById, curation, onlyInst, methodId, targetId, cluster, showNoise, yMin, yMax],
  );

  const filteredAndSearched = React.useMemo(
    () => visible.filter(matchesQuery),
    [visible, matchesQuery],
  );

  const sortedList = React.useMemo(() => {
    const arr = [...filteredAndSearched];
    arr.sort((a, b) =>
      sortBy === "cites" ? b.cites - a.cites : (b.year ?? 0) - (a.year ?? 0) || b.cites - a.cites,
    );
    return arr;
  }, [filteredAndSearched, sortBy]);

  const cites = React.useMemo(
    () =>
      selected
        ? selected.refs.flatMap((id) => {
            const p = byId.get(id);
            return p ? [p] : [];
          })
        : [],
    [selected, byId],
  );
  const citedBy = React.useMemo(
    () => (selected ? data.papers.filter((p) => p.refs.includes(selected.id)) : []),
    [selected, data.papers],
  );
  const neighborIds = React.useMemo(() => {
    if (!selected) return null;
    const set = new Set<string>([selected.id]);
    for (const p of cites) set.add(p.id);
    for (const p of citedBy) set.add(p.id);
    return set;
  }, [selected, cites, citedBy]);

  const maxLogCites = React.useMemo(() => {
    let max = 1;
    for (const p of data.papers) {
      const v = Math.log10(1 + p.cites);
      if (v > max) max = v;
    }
    return Math.ceil(max);
  }, [data.papers]);

  const sx = React.useCallback(
    (p: Paper) =>
      layout === "topics"
        ? MARGIN.left + posOf(p).x * PW
        : MARGIN.left + (((p.year ?? minYear) - yMin) / Math.max(1, yMax - yMin)) * PW,
    [layout, yMin, yMax, minYear, posOf],
  );
  const sy = React.useCallback(
    (p: Paper) =>
      layout === "topics"
        ? MARGIN.top + posOf(p).y * PH
        : MARGIN.top + (1 - Math.log10(1 + p.cites) / maxLogCites) * PH,
    [layout, maxLogCites, posOf],
  );

  const dotColor = (p: Paper) => {
    if (colorBy === "cluster") return clusterColor(p.cluster);
    if (colorBy === "year") return yearColor(p.year ?? minYear, minYear, maxYear);
    const firstMethod = p.methods[0];
    const abs = firstMethod ? methodAbstraction.get(firstMethod) : undefined;
    return abs ? (ABSTRACTION_COLOR[abs] ?? NOISE_COLOR) : NOISE_COLOR;
  };

  const toggleCluster = (id: number) => {
    setCluster((c) => (c === id ? null : id));
    setPage(0);
  };

  const updateCluster = (id: number, patch: ClusterCuration | null) => {
    const clusters = { ...(curation.clusters ?? {}) };
    const idStr = String(id);
    if (patch === null) delete clusters[idStr];
    else clusters[idStr] = { ...clusters[idStr], ...patch };
    onCuration({ ...curation, clusters });
  };

  const baseLabel = (id: number) => data.clusters.find((c) => c.id === id)?.label ?? "";

  const commitRename = (id: number) => {
    const next = renameDraft.trim();
    setEditingCluster(null);
    if (!next) {
      // An empty draft resets to the built label.
      if (curation.clusters?.[String(id)]?.label) updateCluster(id, { label: undefined });
      return;
    }
    if (next !== baseLabel(id)) updateCluster(id, { label: next });
  };

  const clearFlag = (id: number, flag: "hidden" | "mergedInto") => {
    const idStr = String(id);
    const entry = { ...(curation.clusters?.[idStr] ?? {}) };
    delete entry[flag];
    const clusters = { ...(curation.clusters ?? {}) };
    if (entry.label === undefined || entry.label === "") delete clusters[idStr];
    else clusters[idStr] = entry;
    onCuration({ ...curation, clusters });
  };

  // Re-run UMAP in the browser over the stored 2D projection of the papers
  // that remain, so hiding or merging clusters does not leave holes.
  const relayout = async () => {
    if (layoutBusy || visible.length < 4) return;
    setLayoutBusy(true);
    try {
      // Lazy like the sigma.js graph (client-only load): the layout engine
      // is only needed on demand and should not sit in the main bundle.
      const { UMAP } = await import("umap-js");
      const umap = new UMAP({
        nNeighbors: Math.min(15, visible.length - 1),
        minDist: 0.08,
        nComponents: 2,
      });
      const inputs = visible.map((p) => [posOf(p).x, posOf(p).y]);
      const embedding: number[][] = await Promise.resolve(umap.fit(inputs));
      let xMin = Infinity;
      let xMax = -Infinity;
      let yLo = Infinity;
      let yHi = -Infinity;
      for (const [x, y] of embedding) {
        xMin = Math.min(xMin, x);
        xMax = Math.max(xMax, x);
        yLo = Math.min(yLo, y);
        yHi = Math.max(yHi, y);
      }
      const spanX = Math.max(1e-9, xMax - xMin);
      const spanY = Math.max(1e-9, yHi - yLo);
      const next = new Map<string, { x: number; y: number }>();
      visible.forEach((p, i) => {
        next.set(p.id, { x: (embedding[i][0] - xMin) / spanX, y: (embedding[i][1] - yLo) / spanY });
      });
      setCustomPositions(next);
    } catch {
      // The re-layout is best-effort; the stored projection stays in place.
    } finally {
      setLayoutBusy(false);
    }
  };

  const resetAllFilters = () => {
    setQuery("");
    setOnlyInst(false);
    setMethodId("all");
    setTargetId("all");
    setCluster(null);
    setMinY(String(minYear));
    setMaxY(String(maxYear));
    setSelected(null);
    setPage(0);
    onClearExternalFilter();
  };

  const hasFilters =
    query.trim() !== "" ||
    onlyInst ||
    methodId !== "all" ||
    targetId !== "all" ||
    cluster !== null ||
    yMin !== minYear ||
    yMax !== maxYear;

  const panelCluster = cluster !== null ? (effById.get(cluster) ?? null) : null;
  const panelBase = cluster !== null ? data.clusters.find((c) => c.id === cluster) : undefined;
  const schemeEntries = Object.entries(panelBase?.topics ?? {});
  const consensusNames = panelBase?.consensus ?? [];
  const curatedClusters = Object.entries(curation.clusters ?? {})
    .filter(([, entry]) => entry.hidden || entry.mergedInto !== undefined)
    .map(([idStr, entry]) => ({ id: Number(idStr), entry }));

  const yearTicks: number[] = [];
  const span = Math.max(1, yMax - yMin);
  const step = span > 25 ? 10 : span > 10 ? 5 : 2;
  for (let y = Math.ceil(yMin / step) * step; y <= yMax; y += step) yearTicks.push(y);

  const citeTicks = [0, 10, 100, 1000, 10000].filter((v) => Math.log10(1 + v) <= maxLogCites);

  const vw = W / zoom;
  const vh = H / zoom;
  const clampedPanX = Math.max(0, Math.min(W - vw, pan.x));
  const clampedPanY = Math.max(0, Math.min(H - vh, pan.y));

  const applyZoom = (factor: number) => {
    setZoom((z) => {
      const next = Math.max(1, Math.min(8, Number((z * factor).toFixed(2))));
      const nextW = W / next;
      const nextH = H / next;
      const cx = clampedPanX + vw / 2;
      const cy = clampedPanY + vh / 2;
      setPan({
        x: Math.max(0, Math.min(W - nextW, cx - nextW / 2)),
        y: Math.max(0, Math.min(H - nextH, cy - nextH / 2)),
      });
      return next;
    });
  };

  const resetZoom = () => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
  };

  const dot = (p: Paper) => {
    const queryMiss = !matchesQuery(p);
    const neighborMiss = neighborIds !== null && !neighborIds.has(p.id);
    const dim = queryMiss || neighborMiss;
    const isSel = selected?.id === p.id;
    const isCite = selected ? cites.some((c) => c.id === p.id) : false;
    const isCitedBy = selected ? citedBy.some((c) => c.id === p.id) : false;

    return (
      <circle
        key={p.id}
        cx={sx(p)}
        cy={sy(p)}
        r={isSel ? radius(p.cites) + 2.5 : radius(p.cites)}
        fill={dotColor(p)}
        fillOpacity={dim ? 0.06 : isSel || isCite || isCitedBy || p.inst ? 0.92 : 0.56}
        stroke={
          isSel
            ? "var(--foreground)"
            : isCite
              ? "var(--primary)"
              : isCitedBy
                ? "#0072B2"
                : p.inst
                  ? "var(--primary)"
                  : "none"
        }
        strokeWidth={isSel ? 2.5 : isCite || isCitedBy ? 2 : p.inst ? 1.5 : 0}
        className="cursor-pointer"
        onMouseEnter={() => setHovered(p)}
        onMouseLeave={() => setHovered(null)}
        onClick={() => {
          if (dragRef.current?.moved) return;
          setSelected(p);
          onOpenPaper(p);
        }}
      />
    );
  };

  const totalPages = Math.max(1, Math.ceil(sortedList.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages - 1);
  const pagedRows = sortedList.slice(safePage * PAGE_SIZE, (safePage + 1) * PAGE_SIZE);

  return (
    <div>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          type="search"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setPage(0);
          }}
          placeholder="Search title, author or venue"
          aria-label="Search papers"
          className="w-56 min-[1024px]:w-64"
        />
        {hasInst && (
          <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--muted-foreground)]">
            <input
              type="checkbox"
              checked={onlyInst}
              onChange={(e) => {
                setOnlyInst(e.target.checked);
                setPage(0);
              }}
              className="size-4 accent-[var(--primary)]"
            />
            Only home institution
          </label>
        )}
        <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--muted-foreground)]">
          <input
            type="checkbox"
            checked={showNoise}
            onChange={(e) => {
              setShowNoise(e.target.checked);
              setPage(0);
            }}
            className="size-4 accent-[var(--primary)]"
          />
          Show keyword noise ({formatInt(noiseCount)})
        </label>
        <select
          value={methodId}
          onChange={(e) => {
            setMethodId(e.target.value);
            setPage(0);
          }}
          aria-label="Approach"
          className={selectClass}
        >
          <option value="all">All approaches</option>
          {data.methods.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label}
            </option>
          ))}
        </select>
        <select
          value={targetId}
          onChange={(e) => {
            setTargetId(e.target.value);
            setPage(0);
          }}
          aria-label="Target"
          className={selectClass}
        >
          <option value="all">All targets</option>
          {data.targets.map((t) => (
            <option key={t.id} value={t.id}>
              {t.label}
            </option>
          ))}
        </select>
        <div className="flex items-center gap-1 text-xs text-[var(--muted-foreground)]">
          <input
            type="number"
            aria-label="From year"
            value={minY}
            min={minYear}
            max={maxYear}
            onChange={(e) => {
              setMinY(e.target.value);
              setPage(0);
            }}
            className={cn(selectClass, "w-20")}
          />
          <span>to</span>
          <input
            type="number"
            aria-label="To year"
            value={maxY}
            min={minYear}
            max={maxYear}
            onChange={(e) => {
              setMaxY(e.target.value);
              setPage(0);
            }}
            className={cn(selectClass, "w-20")}
          />
        </div>
        <Segmented value={layout} options={LAYOUT_OPTIONS} onChange={setLayout} label="Layout" />
        <Segmented
          value={colorBy}
          options={COLOR_BY_OPTIONS}
          onChange={setColorBy}
          label="Color by"
        />
        <Segmented
          value={viewMode}
          options={VIEW_OPTIONS}
          onChange={setViewMode}
          label="Display mode"
        />
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--muted-foreground)]">
        <div className="flex flex-wrap items-center gap-2">
          <span>
            {formatInt(filteredAndSearched.length)} of {formatInt(data.papers.length)} papers shown.
            Dot size follows citations; the ring marks home-institution papers.
          </span>
          {hasFilters && (
            <Button
              variant="ghost"
              size="sm"
              className="h-auto px-2 py-0.5 text-xs text-[var(--primary-text)]"
              onClick={resetAllFilters}
            >
              Clear filters
            </Button>
          )}
        </div>
        {viewMode === "map" && (
          <div className="flex items-center gap-1.5">
            {layout === "topics" && (
              <label className="mr-2 flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={showLabels}
                  onChange={(e) => setShowLabels(e.target.checked)}
                  className="size-3.5 accent-[var(--primary)]"
                />
                Cluster labels
              </label>
            )}
            <Button
              variant="outline"
              size="sm"
              className="h-7 px-2 text-xs"
              onClick={() => applyZoom(1.5)}
              aria-label="Zoom in"
            >
              +
            </Button>
            <Button
              variant="outline"
              size="sm"
              className="h-7 px-2 text-xs"
              onClick={() => applyZoom(1 / 1.5)}
              disabled={zoom <= 1}
              aria-label="Zoom out"
            >
              −
            </Button>
            {zoom > 1 && (
              <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={resetZoom}>
                Reset ({zoom.toFixed(1)}×)
              </Button>
            )}
            {layout === "topics" && curatedClusters.length > 0 && (
              <Button
                variant="outline"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => void relayout()}
                disabled={layoutBusy}
              >
                {layoutBusy ? "Rearranging…" : "Rearrange map"}
              </Button>
            )}
            {customPositions !== null && (
              <Button
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => setCustomPositions(null)}
              >
                Reset layout
              </Button>
            )}
          </div>
        )}
      </div>

      {viewMode === "map" ? (
        <div className="relative mt-2 overflow-hidden rounded-[var(--radius)] border border-[var(--border)]">
          <svg
            viewBox={`${clampedPanX} ${clampedPanY} ${vw} ${vh}`}
            className={cn("block w-full select-none", zoom > 1 ? "cursor-grab" : "")}
            role="img"
            aria-label={`Scatter plot of ${formatInt(filteredAndSearched.length)} papers, laid out by ${layout === "topics" ? "topic similarity" : "publication year and log citations"}`}
            onPointerDown={(e) => {
              if (zoom <= 1) return;
              dragRef.current = {
                startX: e.clientX,
                startY: e.clientY,
                origPanX: clampedPanX,
                origPanY: clampedPanY,
                moved: false,
              };
            }}
            onPointerMove={(e) => {
              if (!dragRef.current) return;
              const dx = e.clientX - dragRef.current.startX;
              const dy = e.clientY - dragRef.current.startY;
              if (Math.hypot(dx, dy) > 4) dragRef.current.moved = true;
              const rect = e.currentTarget.getBoundingClientRect();
              const scaleX = vw / Math.max(1, rect.width);
              const scaleY = vh / Math.max(1, rect.height);
              setPan({
                x: Math.max(0, Math.min(W - vw, dragRef.current.origPanX - dx * scaleX)),
                y: Math.max(0, Math.min(H - vh, dragRef.current.origPanY - dy * scaleY)),
              });
            }}
            onPointerUp={() => {
              setTimeout(() => {
                dragRef.current = null;
              }, 0);
            }}
          >
            <title>Literature map</title>
            <rect
              x={0}
              y={0}
              width={W}
              height={H}
              fill="transparent"
              onClick={() => {
                if (!dragRef.current?.moved) setSelected(null);
              }}
            />

            {layout === "timeline" && (
              <g>
                {citeTicks.map((v) => {
                  const yPos = MARGIN.top + (1 - Math.log10(1 + v) / maxLogCites) * PH;
                  return (
                    <g key={v}>
                      <line
                        x1={MARGIN.left}
                        y1={yPos}
                        x2={MARGIN.left + PW}
                        y2={yPos}
                        stroke="currentColor"
                        strokeOpacity={0.09}
                      />
                      <text
                        x={MARGIN.left - 8}
                        y={yPos + 4}
                        textAnchor="end"
                        fontSize={10}
                        fill="currentColor"
                        fillOpacity={0.7}
                      >
                        {formatInt(v)}
                      </text>
                    </g>
                  );
                })}
                {yearTicks.map((y) => {
                  const xPos = MARGIN.left + ((y - yMin) / Math.max(1, yMax - yMin)) * PW;
                  return (
                    <g key={y}>
                      <line
                        x1={xPos}
                        y1={MARGIN.top}
                        x2={xPos}
                        y2={MARGIN.top + PH}
                        stroke="currentColor"
                        strokeOpacity={0.08}
                      />
                      <text
                        x={xPos}
                        y={MARGIN.top + PH + 16}
                        textAnchor="middle"
                        fontSize={10.5}
                        fill="currentColor"
                        fillOpacity={0.75}
                      >
                        {y}
                      </text>
                    </g>
                  );
                })}
                <text
                  x={14}
                  y={MARGIN.top + PH / 2}
                  fontSize={10.5}
                  fill="currentColor"
                  fillOpacity={0.75}
                  transform={`rotate(-90 14 ${MARGIN.top + PH / 2})`}
                  textAnchor="middle"
                >
                  Citations (log scale)
                </text>
                <text
                  x={MARGIN.left + PW / 2}
                  y={H - 8}
                  textAnchor="middle"
                  fontSize={10.5}
                  fill="currentColor"
                  fillOpacity={0.75}
                >
                  Publication year
                </text>
              </g>
            )}

            {/* Citation lines for the selected paper */}
            {selected && (
              <g aria-hidden>
                {cites.map((p) => (
                  <line
                    key={`cites-${p.id}`}
                    x1={sx(selected)}
                    y1={sy(selected)}
                    x2={sx(p)}
                    y2={sy(p)}
                    stroke="var(--primary)"
                    strokeWidth={1.25 / Math.sqrt(zoom)}
                    strokeOpacity={0.8}
                  />
                ))}
                {citedBy.map((p) => (
                  <line
                    key={`by-${p.id}`}
                    x1={sx(selected)}
                    y1={sy(selected)}
                    x2={sx(p)}
                    y2={sy(p)}
                    stroke="#0072B2"
                    strokeWidth={1.25 / Math.sqrt(zoom)}
                    strokeOpacity={0.8}
                  />
                ))}
              </g>
            )}

            {/* Home papers render on top of the rest */}
            {visible.filter((p) => !p.inst).map(dot)}
            {visible.filter((p) => p.inst).map(dot)}

            {layout === "topics" &&
              showLabels &&
              clusterLabels.map(({ c, lx, ly }) => (
                <text
                  key={c.id}
                  x={lx}
                  y={ly}
                  fontSize={10 / Math.max(1, Math.sqrt(zoom) * 0.75)}
                  textAnchor="middle"
                  fontWeight={cluster === c.id ? 700 : 600}
                  fill="currentColor"
                  fillOpacity={cluster === null || cluster === c.id ? 0.92 : 0.25}
                  stroke="var(--background)"
                  strokeWidth={3.5 / Math.max(1, Math.sqrt(zoom) * 0.75)}
                  strokeLinejoin="round"
                  paintOrder="stroke"
                  className="cursor-pointer"
                  onClick={() => toggleCluster(c.id)}
                >
                  {c.label} ({c.n})
                </text>
              ))}
          </svg>

          {hovered && (
            <div
              className="pointer-events-none absolute z-10 w-60 -translate-x-1/2 -translate-y-[110%] rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-2 text-xs shadow-md"
              style={{
                left: `${Math.max(12, Math.min(88, ((sx(hovered) - clampedPanX) / vw) * 100))}%`,
                top: `${Math.max(15, Math.min(88, ((sy(hovered) - clampedPanY) / vh) * 100))}%`,
              }}
            >
              <p className="font-medium leading-snug">{hovered.title}</p>
              <p className="mt-0.5 text-[var(--muted-foreground)]">
                {[hovered.year, hovered.venue, `${formatInt(hovered.cites)} citations`]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            </div>
          )}
        </div>
      ) : (
        <div className="mt-2 space-y-2">
          <div className="flex items-center justify-between gap-2 text-xs">
            <span className="text-[var(--muted-foreground)]">
              Showing {formatInt(safePage * PAGE_SIZE + 1)}–
              {formatInt(Math.min((safePage + 1) * PAGE_SIZE, sortedList.length))} of{" "}
              {formatInt(sortedList.length)} papers
            </span>
            <div className="flex items-center gap-2">
              <span className="text-[var(--muted-foreground)]">Sort by:</span>
              <Button
                variant={sortBy === "cites" ? "default" : "outline"}
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => {
                  setSortBy("cites");
                  setPage(0);
                }}
              >
                Citations
              </Button>
              <Button
                variant={sortBy === "year" ? "default" : "outline"}
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => {
                  setSortBy("year");
                  setPage(0);
                }}
              >
                Year
              </Button>
            </div>
          </div>
          <div
            tabIndex={0}
            role="region"
            aria-label="Filtered papers list"
            className="overflow-x-auto rounded-[var(--radius)] border border-[var(--border)]"
          >
            <Table className="min-w-[720px]">
              <TableHeader>
                <TableRow>
                  <TableHead>Title</TableHead>
                  <TableHead className="w-16">Year</TableHead>
                  <TableHead className="w-44">Venue</TableHead>
                  <TableHead className="w-48">Cluster</TableHead>
                  <TableHead className="w-24 text-right">Citations</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {pagedRows.map((p) => (
                  <TableRow key={p.id}>
                    <TableCell>
                      <button
                        type="button"
                        onClick={() => {
                          setSelected(p);
                          onOpenPaper(p);
                        }}
                        className="cursor-pointer text-left text-sm font-medium text-[var(--primary-text)] underline-offset-2 hover:underline"
                      >
                        {p.title}
                      </button>
                      {p.inst && (
                        <span className="ml-2 inline-block align-middle">
                          <Badge>Home</Badge>
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="tabular-nums text-xs">{p.year ?? "–"}</TableCell>
                    <TableCell className="max-w-44 truncate text-xs text-[var(--muted-foreground)]">
                      {p.venue ?? "–"}
                    </TableCell>
                    <TableCell className="text-xs text-[var(--muted-foreground)]">
                      {effById.get(mergedTarget(p.cluster, curation))?.label ?? ""}
                    </TableCell>
                    <TableCell className="text-right text-xs tabular-nums">
                      {formatInt(p.cites)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          {totalPages > 1 && (
            <div className="flex items-center justify-between text-xs">
              <Button
                variant="outline"
                size="sm"
                disabled={safePage === 0}
                onClick={() => setPage((p) => Math.max(0, p - 1))}
              >
                Previous
              </Button>
              <span className="tabular-nums text-[var(--muted-foreground)]">
                Page {safePage + 1} of {totalPages}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={safePage >= totalPages - 1}
                onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
              >
                Next
              </Button>
            </div>
          )}
        </div>
      )}

      {selected && (
        <p className="mt-2 text-xs text-[var(--muted-foreground)]">
          Lines from “{selected.title}”:{" "}
          <span className="font-medium text-[var(--primary-text)]">
            cites in this map ({cites.length})
          </span>
          ,{" "}
          <span className="font-medium text-[#0072B2]">
            cited by in this map ({citedBy.length})
          </span>
          . Click an empty spot to clear.
        </p>
      )}

      {colorBy === "approach" ? (
        <div className="mt-3 flex flex-wrap gap-3 text-xs text-[var(--muted-foreground)]">
          {Object.entries(ABSTRACTION_COLOR).map(([name, color]) => (
            <span key={name} className="inline-flex items-center gap-1.5">
              <span
                aria-hidden
                className="size-2.5 rounded-full"
                style={{ backgroundColor: color }}
              />
              {name}
            </span>
          ))}
        </div>
      ) : colorBy === "year" ? (
        <div className="mt-3 flex items-center gap-2 text-xs text-[var(--muted-foreground)]">
          <span>{minYear}</span>
          <span
            aria-hidden
            className="h-2.5 w-32 rounded-full"
            style={{
              background: `linear-gradient(to right, ${yearColor(minYear, minYear, maxYear)}, ${yearColor(maxYear, minYear, maxYear)})`,
            }}
          />
          <span>{maxYear}</span>
        </div>
      ) : null}

      {cluster !== null && panelCluster && (
        <div
          className="mt-3 rounded-[var(--radius)] border border-[var(--border)] p-3 text-xs"
          role="region"
          aria-label="Selected cluster topics"
        >
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">
              {panelCluster.label} ({formatInt(panelCluster.n)} papers)
            </h3>
            <Button
              variant="ghost"
              size="sm"
              className="h-auto px-2 py-0.5 text-xs"
              onClick={() => setCluster(null)}
            >
              Close
            </Button>
          </div>
          {schemeEntries.length > 0 ? (
            <div className="mt-2 space-y-1.5">
              {schemeEntries.map(([scheme, names]) => (
                <div key={scheme} className="flex flex-wrap items-center gap-1.5">
                  <span className="w-28 shrink-0 text-[var(--muted-foreground)]">
                    {TOPIC_SCHEME_LABELS[scheme] ?? scheme}
                  </span>
                  {names.map((name) => (
                    <span
                      key={name}
                      className="rounded-full border border-[var(--border)] px-2 py-0.5"
                    >
                      {name}
                    </span>
                  ))}
                </div>
              ))}
              {consensusNames.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="w-28 shrink-0 text-[var(--muted-foreground)]">Consensus</span>
                  {consensusNames.map((name) => (
                    <span
                      key={name}
                      className="rounded-full border border-[var(--primary)] px-2 py-0.5 font-medium text-[var(--primary-text)]"
                    >
                      {name}
                    </span>
                  ))}
                  <span className="text-[var(--muted-foreground)]">
                    supported by two or more sources
                  </span>
                </div>
              )}
            </div>
          ) : (
            <p className="mt-1 text-[var(--muted-foreground)]">
              No topic labels stored for this cluster.
            </p>
          )}
        </div>
      )}

      <div className="mt-3 flex flex-wrap gap-2">
        {effective
          .filter((c) => !c.hidden && (showNoise || !c.noise))
          .map((c) => {
            const isMergeTarget = mergeSource !== null && mergeSource !== c.id;
            return (
              <span
                key={c.id}
                className={cn(
                  "flex min-h-11 items-center gap-1 rounded-full border border-[var(--border)] py-1 pl-3 pr-1.5 text-xs min-[1024px]:min-h-0",
                  cluster === c.id && "border-[var(--primary)]",
                  isMergeTarget && "border-dashed",
                )}
              >
                {editingCluster === c.id ? (
                  <Input
                    value={renameDraft}
                    autoFocus
                    onChange={(e) => setRenameDraft(e.target.value)}
                    onBlur={() => commitRename(c.id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") commitRename(c.id);
                      if (e.key === "Escape") setEditingCluster(null);
                    }}
                    aria-label={`Rename cluster ${c.label}`}
                    className="h-6 w-40 px-1 py-0 text-xs"
                  />
                ) : (
                  <button
                    type="button"
                    aria-pressed={cluster === c.id}
                    onClick={() => {
                      if (isMergeTarget && mergeSource !== null) {
                        updateCluster(mergeSource, { mergedInto: c.id });
                        setMergeSource(null);
                        if (cluster === mergeSource || cluster === c.id) setCluster(null);
                      } else {
                        toggleCluster(c.id);
                      }
                    }}
                    aria-label={
                      isMergeTarget && mergeSource !== null
                        ? `Merge ${baseLabel(mergeSource) || mergeSource} into ${c.label}`
                        : undefined
                    }
                    className={cn(
                      "flex cursor-pointer items-center gap-1.5 rounded-full py-1 text-xs",
                      cluster === c.id
                        ? "bg-[var(--primary)] px-2 text-[var(--primary-foreground)]"
                        : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]",
                    )}
                  >
                    <span
                      aria-hidden
                      className="size-2.5 shrink-0 rounded-full"
                      style={{ backgroundColor: clusterColor(c.id) }}
                    />
                    {c.label}
                    <span className="tabular-nums opacity-70">
                      {formatInt(c.n)}
                      {c.inst > 0 ? ` · ${formatInt(c.inst)} home` : ""}
                    </span>
                  </button>
                )}
                {editingCluster !== c.id && (
                  <span className="flex items-center gap-0.5">
                    <button
                      type="button"
                      aria-label={`Rename ${c.label}`}
                      className={chipBtnClass}
                      onClick={() => {
                        setEditingCluster(c.id);
                        setRenameDraft(c.label === baseLabel(c.id) ? "" : c.label);
                      }}
                    >
                      <Pencil aria-hidden className="size-3" />
                    </button>
                    <button
                      type="button"
                      aria-label={
                        mergeSource === c.id
                          ? "Cancel merge"
                          : `Merge ${c.label} into another cluster`
                      }
                      aria-pressed={mergeSource === c.id}
                      className={cn(
                        chipBtnClass,
                        mergeSource === c.id &&
                          "bg-[var(--primary)] text-[var(--primary-foreground)] hover:text-[var(--primary-foreground)]",
                      )}
                      onClick={() => setMergeSource((s) => (s === c.id ? null : c.id))}
                    >
                      <Merge aria-hidden className="size-3" />
                    </button>
                    <button
                      type="button"
                      aria-label={`Hide ${c.label}`}
                      className={chipBtnClass}
                      onClick={() => {
                        updateCluster(c.id, { hidden: true });
                        if (cluster === c.id) setCluster(null);
                        if (mergeSource === c.id) setMergeSource(null);
                      }}
                    >
                      <EyeOff aria-hidden className="size-3" />
                    </button>
                  </span>
                )}
              </span>
            );
          })}
      </div>

      {curatedClusters.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-[var(--muted-foreground)]">
          <span>Hidden or merged clusters:</span>
          {curatedClusters.map(({ id, entry }) => {
            const name = entry.label ?? baseLabel(id);
            const target =
              entry.mergedInto !== undefined
                ? (effById.get(entry.mergedInto)?.label ?? baseLabel(entry.mergedInto))
                : null;
            return (
              <span
                key={id}
                className="flex items-center gap-1.5 rounded-full border border-dashed border-[var(--border)] px-2.5 py-1"
              >
                {name}
                {target !== null && <span aria-hidden>merged into {target}</span>}
                <button
                  type="button"
                  aria-label={target !== null ? `Undo merge of ${name}` : `Show ${name} again`}
                  className={chipBtnClass}
                  onClick={() => clearFlag(id, target !== null ? "mergedInto" : "hidden")}
                >
                  <Undo2 aria-hidden className="size-3" />
                </button>
              </span>
            );
          })}
        </div>
      )}
    </div>
  );
}
