"use client";

/**
 * Timeline view (Litmaps): publication year against score, dot size by
 * citations, seeds and kept papers outlined. Dragging across years sets
 * the year filter; a plain click narrows to a single year.
 */
import { useTranslations } from "next-intl";
import * as React from "react";

import {
  clusterColor,
  hoverTitle,
  STATE_COLORS,
  yearExtent,
  yearTicks,
} from "@/lib/mapper/results-graph";
import { useResultsView, type ResultRow } from "@/lib/mapper/results";

const WIDTH = 640;
const HEIGHT = 280;
const PAD_LEFT = 44;
const PAD_RIGHT = 16;
const PAD_TOP = 12;
const PAD_BOTTOM = 32;

export default function TimelineView() {
  const { visible, checked, focus, setFilters } = useResultsView();
  const t = useTranslations("mapperViews");
  const svgRef = React.useRef<SVGSVGElement | null>(null);
  // Brush start and current x in viewBox coordinates while dragging.
  const brushRef = React.useRef<[number, number] | null>(null);
  const [brush, setBrush] = React.useState<[number, number] | null>(null);

  const placed = visible.filter((row) => row.year !== null);
  const [minYear, maxYear] = yearExtent(placed.map((row) => row.year as number));
  const maxScore = Math.max(1, ...placed.map((row) => row.score));
  const maxCites = Math.max(1, ...placed.map((row) => row.cited_by_count));
  const ticks = yearTicks(minYear, maxYear);

  const px = (year: number) =>
    PAD_LEFT + ((year - minYear) / Math.max(1, maxYear - minYear)) * (WIDTH - PAD_LEFT - PAD_RIGHT);
  const py = (score: number) =>
    HEIGHT - PAD_BOTTOM - (score / maxScore) * (HEIGHT - PAD_TOP - PAD_BOTTOM);

  const toSvgX = (event: React.PointerEvent) => {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect) return 0;
    return ((event.clientX - rect.left) / rect.width) * WIDTH;
  };
  const toYear = (svgX: number) =>
    Math.round(
      minYear + ((svgX - PAD_LEFT) / (WIDTH - PAD_LEFT - PAD_RIGHT)) * (maxYear - minYear),
    );

  const onPointerDown = (event: React.PointerEvent) => {
    event.currentTarget.setPointerCapture(event.pointerId);
    const at = toSvgX(event);
    brushRef.current = [at, at];
    setBrush([at, at]);
  };
  const onPointerMove = (event: React.PointerEvent) => {
    if (!brushRef.current) return;
    const at = toSvgX(event);
    brushRef.current = [brushRef.current[0], at];
    setBrush(brushRef.current);
  };
  const onPointerUp = (event: React.PointerEvent) => {
    const dragging = brushRef.current;
    brushRef.current = null;
    setBrush(null);
    if (!dragging) return;
    const left = Math.min(dragging[0], toSvgX(event));
    const right = Math.max(dragging[0], toSvgX(event));
    const from = toYear(Math.max(left, PAD_LEFT));
    const to = toYear(Math.min(right, WIDTH - PAD_RIGHT));
    if (from < minYear || to > maxYear || to < from) return;
    setFilters({ yearFrom: from, yearTo: to });
  };

  const hoverText = (row: ResultRow) =>
    t("timeline.hoverCited", {
      title: hoverTitle(row),
      year: row.year as number,
      score: row.score.toFixed(2),
      cited: row.cited_by_count,
    });

  if (visible.length === 0) {
    return <p className="py-8 text-center text-sm text-[var(--muted-foreground)]">{t("empty")}</p>;
  }
  if (placed.length === 0) {
    return (
      <p className="py-8 text-center text-sm text-[var(--muted-foreground)]">
        {t("timeline.empty")}
      </p>
    );
  }

  return (
    <div className="space-y-1">
      <svg
        ref={svgRef}
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label={t("timeline.aria", { count: placed.length, min: minYear, max: maxYear })}
        className="w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)]"
      >
        <line
          x1={PAD_LEFT}
          y1={HEIGHT - PAD_BOTTOM}
          x2={WIDTH - PAD_RIGHT}
          y2={HEIGHT - PAD_BOTTOM}
          stroke="var(--border)"
        />
        <line
          x1={PAD_LEFT}
          y1={PAD_TOP}
          x2={PAD_LEFT}
          y2={HEIGHT - PAD_BOTTOM}
          stroke="var(--border)"
        />
        <text
          x={14}
          y={HEIGHT / 2}
          className="fill-current text-xs"
          textAnchor="middle"
          transform={`rotate(-90 14 ${HEIGHT / 2})`}
        >
          {t("timeline.axisScore")}
        </text>
        {ticks.map((year) => (
          <text
            key={year}
            x={px(year)}
            y={HEIGHT - 10}
            textAnchor="middle"
            className="fill-current text-xs"
          >
            {year}
          </text>
        ))}
        {/* Brush target under the dots: drags on empty space pick a year
            range; dots keep their click. */}
        <rect
          x={PAD_LEFT}
          y={PAD_TOP}
          width={WIDTH - PAD_LEFT - PAD_RIGHT}
          height={HEIGHT - PAD_TOP - PAD_BOTTOM}
          fill="transparent"
          className="cursor-crosshair"
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
        />
        {brush && (
          <rect
            x={Math.min(brush[0], brush[1])}
            y={PAD_TOP}
            width={Math.abs(brush[1] - brush[0])}
            height={HEIGHT - PAD_TOP - PAD_BOTTOM}
            fill="var(--brand-tint)"
            fillOpacity={0.15}
            stroke="var(--brand-tint-border)"
            pointerEvents="none"
          />
        )}
        {placed.map((row) => {
          const year = row.year as number;
          const radius = 3 + 5 * Math.sqrt(Math.max(0, row.cited_by_count) / maxCites);
          const cx = px(year);
          const cy = py(row.score);
          const stateStroke =
            row.state === "core"
              ? STATE_COLORS.core
              : row.state === "included"
                ? STATE_COLORS.included
                : "var(--card)";
          return (
            <g key={row.work_id} className="cursor-pointer" onClick={() => focus(row.work_id)}>
              <circle
                cx={cx}
                cy={cy}
                r={radius}
                fill={clusterColor(row.cluster)}
                stroke={stateStroke}
                strokeWidth={row.state === "core" || row.state === "included" ? 2 : 1}
              />
              {checked.has(row.work_id) && (
                <circle
                  cx={cx}
                  cy={cy}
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
      </svg>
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
        <span>{t("timeline.legendCites")}</span>
      </p>
    </div>
  );
}
