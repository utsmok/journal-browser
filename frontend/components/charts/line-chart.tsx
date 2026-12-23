"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

export type LinePoint = { x: number; y: number | null };
export type LineSeries = { id: string; label: string; color: string; points: LinePoint[] };

export type ScatterMarker = {
  x: number;
  y: number;
  label?: string;
  color?: string;
};

export type LineChartProps = {
  series: LineSeries[];
  /** Stack the series into areas, first series at the bottom. */
  stacked?: boolean;
  /** The last x is an incomplete year: draw the segment into it dashed. */
  partialLastX?: boolean;
  /** Draw a dot on the first series that has a value at this x index,
   * e.g. the picked set on a Pareto curve. */
  markerAt?: number;
  /** Draw a distinct dot + ring at exact (x, y) coordinates in plot space. */
  scatterMarker?: ScatterMarker;
  /** Series ids to hide from the plot, scaling, and tooltip. */
  hiddenIds?: ReadonlySet<string>;
  /** Series id to highlight; non-highlighted series dim to ~25% opacity. */
  highlightId?: string | null;
  /** Explicit step for thinning x-axis tick labels. */
  xTickStep?: number;
  /** Leave 10% space above the tallest visible point, so a line at the
   * data max does not pin to the frame (share data). */
  yHeadroom?: boolean;
  height?: number;
  yLabel: string;
  formatValue: (value: number) => string;
  ariaLabel: string;
};

type Segment = { points: string; dashed: boolean };

/** Hand-rolled line/area chart (no chart library) in the house style of
 * OrgTypeTrend: a stretched viewBox for the plot, tick labels in HTML
 * outside it, and a visually hidden table for assistive technology. The
 * plot is focusable; hover and the arrow keys drive a crosshair whose
 * tooltip lists every series. Null values leave gaps. */
export function LineChart({
  series,
  stacked = false,
  partialLastX = false,
  markerAt,
  scatterMarker,
  hiddenIds,
  highlightId,
  xTickStep,
  yHeadroom,
  height = 280,
  yLabel,
  formatValue,
  ariaLabel,
}: LineChartProps) {
  const t = useTranslations("charts");
  const [active, setActive] = React.useState<number | null>(null);
  const xs = [...new Set(series.flatMap((s) => s.points.map((p) => p.x)))].sort((a, b) => a - b);
  const n = xs.length;
  if (n === 0) return null;
  const visibleSeries = hiddenIds?.size ? series.filter((s) => !hiddenIds.has(s.id)) : series;
  const px = (i: number) => ((i + 0.5) / n) * 100;
  const pxForX = (targetX: number) => {
    if (n === 1 || targetX <= xs[0]) return px(0);
    if (targetX >= xs[n - 1]) return px(n - 1);
    for (let i = 0; i < n - 1; i++) {
      if (targetX >= xs[i] && targetX <= xs[i + 1]) {
        if (xs[i] === xs[i + 1]) return px(i);
        const ratio = (targetX - xs[i]) / (xs[i + 1] - xs[i]);
        return px(i) + ratio * (px(i + 1) - px(i));
      }
    }
    return px(n - 1);
  };
  const seriesValues = visibleSeries.map((s) => {
    const byX = new Map(s.points.map((p) => [p.x, p.y]));
    return xs.map((x) => byX.get(x) ?? null);
  });
  const totals = xs.map((_, i) => seriesValues.reduce((acc, vals) => acc + (vals[i] ?? 0), 0));
  const baseAt = (si: number, i: number) => {
    let acc = 0;
    for (let j = 0; j < si; j++) acc += seriesValues[j][i] ?? 0;
    return acc;
  };
  const dataMax = stacked
    ? Math.max(1, ...totals)
    : Math.max(1, ...seriesValues.flatMap((vals) => vals.filter((v): v is number => v !== null)));
  const max = !stacked && yHeadroom ? dataMax * 1.1 : dataMax;
  const py = (v: number) => 100 - (v / max) * 100;
  const clampedPy = (v: number) => Math.min(100, Math.max(0, py(v)));
  // Counts arrive as integers, so the half tick must not read "22,000.5";
  // share and per-1,000 data keep their decimals.
  const integerData = seriesValues.flat().every((v) => v === null || Number.isInteger(v));
  const midTick = integerData ? Math.round(max / 2) : max / 2;

  /** Contiguous runs of non-null values, with the index of their first x. */
  const runsOf = (vals: (number | null)[]) => {
    const runs: { start: number; ys: number[] }[] = [];
    let ys: number[] = [];
    let start = 0;
    vals.forEach((v, i) => {
      if (v === null) {
        if (ys.length > 0) runs.push({ start, ys });
        ys = [];
      } else {
        if (ys.length === 0) start = i;
        ys.push(v);
      }
    });
    if (ys.length > 0) runs.push({ start, ys });
    return runs;
  };
  const pointsFor = (start: number, ys: number[]) =>
    ys.map((y, k) => `${px(start + k)},${py(y)}`).join(" ");
  /** One polyline per solid stretch plus a dashed tail for the partial year. */
  const segmentsFor = (vals: (number | null)[]): Segment[] => {
    const out: Segment[] = [];
    for (const run of runsOf(vals)) {
      if (run.ys.length < 2) continue;
      const dashedTail = partialLastX && run.start + run.ys.length - 1 === n - 1;
      const solid = dashedTail ? run.ys.slice(0, -1) : run.ys;
      if (solid.length >= 2) out.push({ points: pointsFor(run.start, solid), dashed: false });
      if (dashedTail)
        out.push({
          points: pointsFor(run.start + run.ys.length - 2, run.ys.slice(-2)),
          dashed: true,
        });
    }
    return out;
  };
  const areaPath = (si: number, vals: (number | null)[]) => {
    const parts: { d: string; tail: boolean }[] = [];
    const buildPoly = (start: number, slice: number[]) => {
      const top = slice.map((y, k) => {
        const i = start + k;
        return `${px(i)},${py(y + baseAt(si, i))}`;
      });
      const bottom = slice
        .map((_, k) => {
          const i = start + k;
          return `${px(i)},${py(baseAt(si, i))}`;
        })
        .reverse();
      return `M ${top.join(" L ")} L ${bottom.join(" L ")} Z`;
    };
    for (const run of runsOf(vals)) {
      const hasTail = partialLastX && run.ys.length >= 2 && run.start + run.ys.length - 1 === n - 1;
      if (!hasTail) {
        parts.push({ d: buildPoly(run.start, run.ys), tail: false });
      } else {
        const solid = run.ys.slice(0, -1);
        if (solid.length >= 2) parts.push({ d: buildPoly(run.start, solid), tail: false });
        parts.push({
          d: buildPoly(run.start + run.ys.length - 2, run.ys.slice(-2)),
          tail: true,
        });
      }
    }
    return parts;
  };
  const boundaryValues = (si: number) =>
    seriesValues[si].map((v, i) => (v === null ? null : v + baseAt(si, i)));

  const fmt = (v: number | null) => (v === null ? "—" : formatValue(v));
  const move = (e: React.PointerEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    setActive(Math.min(n - 1, Math.max(0, Math.floor(((e.clientX - rect.left) / rect.width) * n))));
  };
  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    setActive((a) => {
      const base = a ?? n - 1;
      return Math.min(n - 1, Math.max(0, base + (e.key === "ArrowLeft" ? -1 : 1)));
    });
  };
  const activeX = active === null ? null : xs[active];
  const activePx = active === null ? 0 : px(active);
  const tooltipOnLeft = activePx > 55;
  const activeRows =
    active === null
      ? []
      : visibleSeries
          .map((s, si) => ({ series: s, value: seriesValues[si][active] }))
          .sort((a, b) => {
            if (a.value === null && b.value === null) return 0;
            if (a.value === null) return 1;
            if (b.value === null) return -1;
            return b.value - a.value;
          });
  const markerValue =
    markerAt !== undefined && markerAt >= 0 && markerAt < n
      ? (seriesValues.map((vals) => vals[markerAt]).find((v) => v !== null) ?? null)
      : null;
  const isVisibleXTick = (i: number) => {
    if (xTickStep !== undefined && xTickStep > 0) {
      return (
        i === 0 || i === n - 1 || (i % xTickStep === 0 && n - 1 - i >= Math.ceil(xTickStep / 2))
      );
    }
    if (n > 14) {
      const autoStep = n > 35 ? 10 : 5;
      return i === 0 || i === n - 1 || (i % autoStep === 0 && n - 1 - i >= Math.ceil(autoStep / 2));
    }
    return true;
  };
  const thinnedTicks = (xTickStep !== undefined && xTickStep > 0) || n > 14;
  return (
    <div>
      <div className="flex gap-2" style={{ height }}>
        <div
          className="flex w-12 shrink-0 flex-col justify-between text-right text-[11px] tabular-nums text-[var(--muted-foreground)]"
          aria-hidden
        >
          <span>{formatValue(max)}</span>
          <span>{formatValue(midTick)}</span>
          <span>{formatValue(0)}</span>
        </div>
        <div
          className="relative min-w-0 flex-1"
          role="img"
          aria-label={ariaLabel}
          tabIndex={0}
          onPointerMove={move}
          onPointerLeave={() => setActive(null)}
          onFocus={() => setActive((a) => a ?? n - 1)}
          onBlur={() => setActive(null)}
          onKeyDown={onKeyDown}
        >
          <svg
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            className="absolute inset-0 size-full overflow-visible"
            aria-hidden
          >
            {[0, 50, 100].map((gy) => (
              <line
                key={gy}
                x1={0}
                x2={100}
                y1={gy}
                y2={gy}
                stroke="var(--border)"
                strokeWidth={1}
                vectorEffect="non-scaling-stroke"
              />
            ))}
            {stacked &&
              visibleSeries.map((s, si) => {
                const dimmed = highlightId != null && highlightId !== s.id;
                return areaPath(si, seriesValues[si]).map((part) => (
                  <path
                    key={`${s.id}-${part.tail ? "tail" : "solid"}-${part.d}`}
                    d={part.d}
                    fill={s.color}
                    fillOpacity={part.tail ? (dimmed ? 0.15 : 0.45) : dimmed ? 0.25 : 1}
                  />
                ));
              })}
            {visibleSeries.map((s, si) => {
              const segments = stacked
                ? segmentsFor(boundaryValues(si))
                : segmentsFor(seriesValues[si]);
              const isHighlighted = highlightId != null && highlightId === s.id;
              const isDimmed = highlightId != null && highlightId !== s.id;
              return segments.map((segment) => (
                <polyline
                  key={`${s.id}-${segment.points}`}
                  points={segment.points}
                  fill="none"
                  stroke={s.color}
                  strokeWidth={isHighlighted ? 3 : stacked ? 1.5 : 2}
                  strokeOpacity={isDimmed ? 0.25 : 1}
                  strokeLinejoin="round"
                  strokeDasharray={segment.dashed ? "4 3" : undefined}
                  vectorEffect="non-scaling-stroke"
                />
              ));
            })}
            {active !== null && (
              <line
                x1={activePx}
                x2={activePx}
                y1={0}
                y2={100}
                stroke="var(--foreground)"
                strokeWidth={1}
                vectorEffect="non-scaling-stroke"
              />
            )}
          </svg>
          {active !== null &&
            !stacked &&
            visibleSeries.map((s, si) => {
              const val = seriesValues[si][active];
              if (val === null) return null;
              const isDimmed = highlightId != null && highlightId !== s.id;
              return (
                <span
                  key={`dot-${s.id}`}
                  aria-hidden
                  className="pointer-events-none absolute size-2 -translate-x-1/2 -translate-y-1/2 rounded-full border border-[var(--card)]"
                  style={{
                    left: `${activePx}%`,
                    top: `${py(val)}%`,
                    backgroundColor: s.color,
                    opacity: isDimmed ? 0.25 : 1,
                  }}
                />
              );
            })}
          {markerValue !== null && markerAt !== undefined && (
            <span
              aria-hidden
              className="pointer-events-none absolute size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border border-[var(--card)] bg-[var(--primary)]"
              style={{ left: `${px(markerAt)}%`, top: `${py(markerValue)}%` }}
            />
          )}
          {scatterMarker && (
            <span
              aria-hidden
              data-testid="scatter-marker"
              title={scatterMarker.label}
              className="pointer-events-none absolute size-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-[var(--card)] shadow-sm"
              style={{
                left: `${pxForX(scatterMarker.x)}%`,
                top: `${clampedPy(scatterMarker.y)}%`,
                backgroundColor: scatterMarker.color ?? "var(--primary)",
                boxShadow: `0 0 0 4px color-mix(in srgb, ${scatterMarker.color ?? "var(--primary)"} 25%, transparent)`,
              }}
            />
          )}
          {activeX !== null && (
            <div
              aria-hidden
              data-testid="line-chart-tooltip"
              className={`pointer-events-none absolute top-2 z-10 max-h-60 overflow-y-auto rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-xs shadow-sm ${tooltipOnLeft ? "mr-2" : "ml-2"}`}
              style={tooltipOnLeft ? { right: `${100 - activePx}%` } : { left: `${activePx}%` }}
            >
              <div className="mb-0.5 font-medium tabular-nums text-[var(--foreground)]">
                {activeX}
              </div>
              {activeRows.map(({ series: s, value }) => (
                <div
                  key={s.id}
                  className="flex items-center gap-1.5 whitespace-nowrap tabular-nums"
                >
                  <span
                    className="size-2 shrink-0 rounded-full"
                    style={{ backgroundColor: s.color }}
                  />
                  <span>
                    {s.label} {fmt(value)}
                  </span>
                </div>
              ))}
              {stacked && (
                <div className="mt-0.5 border-t border-[var(--border)] pt-0.5 font-medium whitespace-nowrap tabular-nums">
                  {t("total")} {formatValue(totals[active ?? 0])}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
      <div className="mt-1 flex gap-2" aria-hidden>
        <span className="w-12 shrink-0" />
        <div className="flex min-w-0 flex-1">
          {xs.map((x, i) => {
            const visible = isVisibleXTick(i);
            return (
              <span
                key={x}
                className={`min-w-0 flex-1 text-center text-[11px] tabular-nums text-[var(--muted-foreground)] ${
                  thinnedTicks
                    ? "overflow-visible whitespace-nowrap"
                    : `overflow-hidden ${i % 2 === 1 ? "max-sm:invisible" : ""}`
                }`}
              >
                {visible ? x : ""}
              </span>
            );
          })}
        </div>
      </div>
      <div className="sr-only">
        <table>
          <caption>
            {ariaLabel} ({yLabel})
          </caption>
          <thead>
            <tr>
              <th scope="col" />
              {visibleSeries.map((s) => (
                <th key={s.id} scope="col">
                  {s.label}
                </th>
              ))}
              {stacked && <th scope="col">{t("total")}</th>}
            </tr>
          </thead>
          <tbody>
            {xs.map((x, i) => (
              <tr key={x}>
                <th scope="row">{x}</th>
                {seriesValues.map((vals, si) => (
                  <td key={visibleSeries[si].id}>{fmt(vals[i])}</td>
                ))}
                {stacked && <td>{formatValue(totals[i])}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
