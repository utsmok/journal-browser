"use client";

/**
 * Clusters view (Open Knowledge Maps / Asta topics): papers placed by
 * their stored embedding coordinates and coloured by topic group, with
 * group terms at each centre and a legend that filters by group.
 */
import { useTranslations } from "next-intl";
import * as React from "react";

import {
  clusterCentroids,
  clusterColor,
  hoverTitle,
  NO_CLUSTER_COLOR,
  STATE_COLORS,
  truncate,
} from "@/lib/mapper/results-graph";
import { useResultsView, type ResultRow } from "@/lib/mapper/results";

import { cn } from "@/lib/utils";

const WIDTH = 640;
const HEIGHT = 440;
const PAD = 24;

export default function ClustersView() {
  const { visible, data, checked, focus, filters, setFilters } = useResultsView();
  const t = useTranslations("mapperViews");

  const placed = visible.filter((row) => row.x !== null && row.y !== null);
  const unplaced = visible.length - placed.length;
  const clusters = [...(data?.clusters ?? [])].sort((a, b) => b.size - a.size);
  const clustersById = new Map(clusters.map((cluster) => [cluster.id, cluster]));
  const centroids = React.useMemo(() => clusterCentroids(visible), [visible]);
  const maxScore = Math.max(1, ...placed.map((row) => row.score));

  const px = (value: number) => PAD + value * (WIDTH - 2 * PAD);
  const py = (value: number) => HEIGHT - PAD - value * (HEIGHT - 2 * PAD);

  const hoverText = (row: ResultRow) => {
    const score = row.score.toFixed(2);
    return row.year === null
      ? t("hover.noYear", { title: hoverTitle(row), score })
      : t("hover.title", { title: hoverTitle(row), year: row.year, score });
  };

  const toggleCluster = (id: number) => {
    const active = filters.clusters.includes(id);
    setFilters({
      clusters: active ? filters.clusters.filter((c) => c !== id) : [...filters.clusters, id],
    });
  };

  if (visible.length === 0) {
    return <p className="py-8 text-center text-sm text-[var(--muted-foreground)]">{t("empty")}</p>;
  }

  return (
    <div className="space-y-1">
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_260px]">
        {placed.length === 0 ? (
          <p className="py-8 text-center text-sm text-[var(--muted-foreground)]">
            {t("clusters.empty")}
          </p>
        ) : (
          <svg
            viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
            role="img"
            aria-label={t("clusters.aria", { count: placed.length, clusters: clusters.length })}
            className="w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)]"
          >
            {placed.map((row) => {
              const radius = 3 + 3 * Math.sqrt(Math.max(0, row.score) / maxScore);
              const stateStroke =
                row.state === "core"
                  ? STATE_COLORS.core
                  : row.state === "included"
                    ? STATE_COLORS.included
                    : "var(--card)";
              return (
                <g key={row.work_id} className="cursor-pointer" onClick={() => focus(row.work_id)}>
                  <circle
                    cx={px(row.x as number)}
                    cy={py(row.y as number)}
                    r={radius}
                    fill={clusterColor(row.cluster)}
                    stroke={stateStroke}
                    strokeWidth={row.state === "core" || row.state === "included" ? 2 : 1}
                  />
                  {checked.has(row.work_id) && (
                    <circle
                      cx={px(row.x as number)}
                      cy={py(row.y as number)}
                      r={radius + 3}
                      fill="none"
                      stroke="var(--foreground)"
                      strokeDasharray="3 2"
                    />
                  )}
                  <title>{hoverText(row)}</title>
                </g>
              );
            })}
            {[...centroids.entries()].map(([id, centroid]) => (
              <text
                key={id}
                x={px(centroid.x)}
                y={py(centroid.y) - 8}
                textAnchor="middle"
                className="fill-current text-[11px] font-medium"
                stroke="var(--card)"
                strokeWidth={3}
                paintOrder="stroke"
              >
                {truncate(clustersById.get(id)?.label ?? `#${id}`, 28)}
              </text>
            ))}
          </svg>
        )}
        <div className="space-y-1">
          {unplaced > 0 && (
            <p className="text-xs text-[var(--muted-foreground)]">
              {t("clusters.unplaced", { count: unplaced })}
            </p>
          )}
          {clusters.map((cluster) => {
            const active = filters.clusters.includes(cluster.id);
            return (
              <button
                key={cluster.id}
                type="button"
                aria-pressed={active}
                onClick={() => toggleCluster(cluster.id)}
                className={cn(
                  "flex w-full flex-col items-start gap-0.5 rounded-[var(--radius)] px-2 py-1.5 text-left text-xs hover:bg-[var(--muted)]",
                  active && "bg-[var(--brand-tint-bg)] ring-1 ring-[var(--brand-tint-border)]",
                )}
              >
                <span className="flex w-full items-center gap-1.5 font-medium">
                  <span
                    aria-hidden
                    className="inline-block size-2.5 shrink-0 rounded-full"
                    style={{ backgroundColor: clusterColor(cluster.id) }}
                  />
                  <span className="truncate">{cluster.label}</span>
                  <span className="ml-auto tabular-nums text-[var(--muted-foreground)]">
                    {cluster.size}
                  </span>
                </span>
                <span className="w-full truncate text-[var(--muted-foreground)]">
                  {cluster.terms.slice(0, 3).join(", ")}
                </span>
                <span className="text-[var(--muted-foreground)]">
                  {t("clusters.legendMeta", {
                    seeds: cluster.seeds,
                    kept: cluster.kept,
                    mean: cluster.mean_score.toFixed(2),
                  })}
                </span>
              </button>
            );
          })}
        </div>
      </div>
      <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--muted-foreground)]">
        <span>
          <span
            aria-hidden
            className="mr-1 inline-block size-2.5 rounded-full"
            style={{ backgroundColor: STATE_COLORS.core }}
          />
          {t("network.legendSeeds")}
        </span>
        <span>
          <span
            aria-hidden
            className="mr-1 inline-block size-2.5 rounded-full"
            style={{ backgroundColor: STATE_COLORS.included }}
          />
          {t("network.legendKept")}
        </span>
        <span>
          <span
            aria-hidden
            className="mr-1 inline-block size-2.5 rounded-full"
            style={{ backgroundColor: NO_CLUSTER_COLOR }}
          />
          {t("network.legendNoCluster")}
        </span>
      </p>
    </div>
  );
}
