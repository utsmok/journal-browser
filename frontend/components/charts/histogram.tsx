"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

export type HistogramBar = {
  label: string;
  parts: { id: string; label?: string; color: string; value: number }[];
};

export type HistogramProps = {
  bars: HistogramBar[];
  xName: string;
  formatValue: (value: number) => string;
  /** Vertical line at one column, e.g. the median age. */
  marker?: { index: number; label: string };
  ariaLabel: string;
};

/** Stacked vertical bars drawn by hand in SVG (no chart library), in the
 * house style of OaTrend: a stretched viewBox for the plot, tick labels in
 * HTML outside it, and a visually hidden table for assistive technology.
 * Parts stack bottom-up in the order given. */
export function Histogram({ bars, xName, formatValue, marker, ariaLabel }: HistogramProps) {
  const t = useTranslations("charts");
  const [active, setActive] = React.useState<number | null>(null);
  if (bars.length === 0) return null;
  const n = bars.length;
  const total = (bar: HistogramBar) => bar.parts.reduce((acc, p) => acc + p.value, 0);
  const max = Math.max(1, ...bars.map(total));
  // Counts arrive as integers, so the half tick must not read "22,000.5".
  const integerData = bars.every((bar) => bar.parts.every((p) => Number.isInteger(p.value)));
  const midTick = integerData ? Math.round(max / 2) : max / 2;
  const partIds = [...new Set(bars.flatMap((bar) => bar.parts.map((p) => p.id)))];
  const center = (i: number) => ((i + 0.5) / n) * 100;
  const markerCenter = marker ? center(Math.min(n - 1, Math.max(0, marker.index))) : 0;
  const markerLabelLeft = Math.min(88, Math.max(12, markerCenter));
  const move = (e: React.PointerEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width <= 0) return;
    setActive(Math.min(n - 1, Math.max(0, Math.floor(((e.clientX - rect.left) / rect.width) * n))));
  };
  const onKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    setActive((a) => {
      const base = a ?? 0;
      return Math.min(n - 1, Math.max(0, base + (e.key === "ArrowLeft" ? -1 : 1)));
    });
  };
  const activeBar = active === null ? null : bars[active];
  const activeCenter = active === null ? 0 : center(active);
  const tooltipOnLeft = activeCenter > 55;
  const thinnedTicks = n > 16;
  const isVisibleXTick = (i: number) => {
    if (!thinnedTicks) return true;
    const step = n > 24 ? 5 : 2;
    return i === 0 || i === n - 1 || (i % step === 0 && n - 1 - i >= Math.ceil(step / 2));
  };
  return (
    <div>
      <div className="flex gap-2" style={{ height: 176 }}>
        <div
          aria-hidden
          className="flex w-12 shrink-0 flex-col justify-between text-right text-[11px] tabular-nums text-[var(--muted-foreground)]"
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
          onFocus={() => setActive((a) => a ?? 0)}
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
            {active !== null && (
              <rect
                x={(active / n) * 100}
                y={0}
                width={100 / n}
                height={100}
                fill="var(--foreground)"
                fillOpacity={0.06}
              />
            )}
            {marker && (
              <line
                x1={markerCenter}
                x2={markerCenter}
                y1={0}
                y2={100}
                stroke="var(--foreground)"
                strokeWidth={1.5}
                vectorEffect="non-scaling-stroke"
              />
            )}
            {bars.map((bar, i) => {
              const half = (0.35 / n) * 100;
              let acc = 0;
              return (
                <g key={bar.label}>
                  {bar.parts
                    .filter((p) => p.value > 0)
                    .map((p) => {
                      const y0 = acc;
                      acc += p.value;
                      return (
                        <rect
                          key={p.id}
                          x={center(i) - half}
                          y={100 - (acc / max) * 100}
                          width={half * 2}
                          height={((acc - y0) / max) * 100}
                          fill={p.color}
                        />
                      );
                    })}
                </g>
              );
            })}
          </svg>
          {marker && (
            <span
              data-testid="histogram-marker"
              className="pointer-events-none absolute top-0 -translate-x-1/2 rounded-[var(--radius)] bg-[var(--card)] px-1 text-[11px] font-medium whitespace-nowrap text-[var(--foreground)]"
              style={{ left: `${markerLabelLeft}%` }}
            >
              {marker.label}
            </span>
          )}
          {activeBar !== null && (
            <div
              aria-hidden
              data-testid="histogram-tooltip"
              className={`pointer-events-none absolute top-2 z-10 max-h-60 overflow-y-auto rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2.5 py-1.5 text-xs shadow-sm ${tooltipOnLeft ? "mr-2" : "ml-2"}`}
              style={
                tooltipOnLeft ? { right: `${100 - activeCenter}%` } : { left: `${activeCenter}%` }
              }
            >
              <div className="mb-0.5 font-medium tabular-nums text-[var(--foreground)]">
                {activeBar.label}
              </div>
              {activeBar.parts
                .filter((p) => p.value > 0)
                .map((p) => (
                  <div
                    key={p.id}
                    className="flex items-center gap-1.5 whitespace-nowrap tabular-nums"
                  >
                    <span
                      className="size-2 shrink-0 rounded-full"
                      style={{ backgroundColor: p.color }}
                    />
                    <span>
                      {p.label ?? p.id} {formatValue(p.value)}
                    </span>
                  </div>
                ))}
              <div className="mt-0.5 border-t border-[var(--border)] pt-0.5 font-medium whitespace-nowrap tabular-nums">
                {t("total")} {formatValue(total(activeBar))}
              </div>
            </div>
          )}
        </div>
      </div>
      <div className="mt-1 flex gap-2" aria-hidden>
        <span className="w-12 shrink-0" />
        <div className="flex min-w-0 flex-1">
          {bars.map((bar, i) => {
            const visible = isVisibleXTick(i);
            return (
              <span
                key={bar.label}
                className={`min-w-0 flex-1 text-center text-[11px] tabular-nums text-[var(--muted-foreground)] ${
                  thinnedTicks
                    ? "overflow-visible whitespace-nowrap"
                    : `overflow-hidden ${i % 2 === 1 ? "max-sm:invisible" : ""}`
                }`}
              >
                {visible ? bar.label : ""}
              </span>
            );
          })}
        </div>
      </div>
      <div className="sr-only">
        <table>
          <caption>{ariaLabel}</caption>
          <thead>
            <tr>
              <th scope="col">{xName}</th>
              {partIds.map((id) => (
                <th key={id} scope="col">
                  {bars.flatMap((bar) => bar.parts).find((p) => p.id === id)?.label ?? id}
                </th>
              ))}
              <th scope="col">{t("total")}</th>
            </tr>
          </thead>
          <tbody>
            {bars.map((bar) => (
              <tr key={bar.label}>
                <th scope="row">{bar.label}</th>
                {partIds.map((id) => (
                  <td key={id}>{formatValue(bar.parts.find((p) => p.id === id)?.value ?? 0)}</td>
                ))}
                <td>{formatValue(total(bar))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
