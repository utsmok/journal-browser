"use client";

import { useTranslations } from "next-intl";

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
  if (bars.length === 0) return null;
  const total = (bar: HistogramBar) => bar.parts.reduce((acc, p) => acc + p.value, 0);
  const max = Math.max(1, ...bars.map(total));
  // Counts arrive as integers, so the half tick must not read "22,000.5".
  const integerData = bars.every((bar) => bar.parts.every((p) => Number.isInteger(p.value)));
  const midTick = integerData ? Math.round(max / 2) : max / 2;
  const partIds = [...new Set(bars.flatMap((bar) => bar.parts.map((p) => p.id)))];
  const tooltip = (bar: HistogramBar) =>
    [
      ...bar.parts
        .filter((p) => p.value > 0)
        .map((p) => `${p.label ?? p.id} ${formatValue(p.value)}`),
      `${t("total")} ${formatValue(total(bar))}`,
    ].join(", ");
  const center = (i: number) => ((i + 0.5) / bars.length) * 100;
  const markerCenter = marker ? center(Math.min(bars.length - 1, Math.max(0, marker.index))) : 0;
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
        <div className="relative min-w-0 flex-1" role="img" aria-label={ariaLabel}>
          <svg
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            className="absolute inset-0 size-full overflow-visible"
            aria-hidden
          >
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
              const half = (0.35 / bars.length) * 100;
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
          <div className="absolute inset-0 flex" aria-hidden>
            {bars.map((bar) => (
              <div key={bar.label} className="h-full min-w-0 flex-1" title={tooltip(bar)} />
            ))}
          </div>
          {marker && (
            <span
              className="pointer-events-none absolute top-0 -translate-x-1/2 rounded-[var(--radius)] bg-[var(--card)] px-1 text-[11px] font-medium text-[var(--foreground)]"
              style={{ left: `${markerCenter}%` }}
            >
              {marker.label}
            </span>
          )}
        </div>
      </div>
      <div className="mt-1 flex gap-2" aria-hidden>
        <span className="w-12 shrink-0" />
        <div className="flex min-w-0 flex-1">
          {bars.map((bar, i) => (
            <span
              key={bar.label}
              className={`min-w-0 flex-1 overflow-hidden text-center text-[11px] tabular-nums text-[var(--muted-foreground)] ${i % 2 === 1 ? "max-sm:invisible" : ""}`}
            >
              {bar.label}
            </span>
          ))}
        </div>
      </div>
      <table className="sr-only">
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
  );
}
