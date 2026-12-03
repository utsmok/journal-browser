"use client";

import { useTranslations } from "next-intl";
import * as React from "react";

export type HeatmapProps = {
  xLabels: string[];
  yLabels: string[];
  /** values[rowIndex][columnIndex]; the row is the yLabels entry. */
  values: (number | null)[][];
  xName: string;
  yName: string;
  formatValue: (value: number) => string;
  cellLabel: (x: string, y: string, value: number | null) => string;
};

/** Citing-year x publication-year grid (no chart library). Cell darkness
 * follows the base-10 logarithm of the value, scaled between the smallest
 * and largest non-zero value; zero and null cells stay empty. Cells are
 * reachable with the arrow keys (roving tabindex) and carry their value as
 * accessible name and native tooltip. */
export function Heatmap({
  xLabels,
  yLabels,
  values,
  xName,
  yName,
  formatValue,
  cellLabel,
}: HeatmapProps) {
  const t = useTranslations("charts");
  const [active, setActive] = React.useState<{ r: number; c: number } | null>(null);
  const cellRefs = React.useRef(new Map<string, HTMLDivElement>());
  let min = Infinity;
  let max = -Infinity;
  for (const row of values) {
    for (const v of row) {
      if (v === null || v <= 0) continue;
      min = Math.min(min, v);
      max = Math.max(max, v);
    }
  }
  const hasScale = min !== Infinity;
  /** Tint strength of var(--primary) over the card surface, in percent. */
  const shade = (v: number | null) => {
    if (!hasScale || v === null || v <= 0) return 0;
    const f =
      min === max ? 1 : (Math.log10(v) - Math.log10(min)) / (Math.log10(max) - Math.log10(min));
    return Math.round((0.15 + 0.85 * f) * 100);
  };
  const move = (r: number, c: number) => {
    const nr = Math.min(yLabels.length - 1, Math.max(0, r));
    const nc = Math.min(xLabels.length - 1, Math.max(0, c));
    setActive({ r: nr, c: nc });
    cellRefs.current.get(`${nr}-${nc}`)?.focus();
  };
  const onKeyDown = (e: React.KeyboardEvent, r: number, c: number) => {
    const deltas: Record<string, [number, number]> = {
      ArrowLeft: [0, -1],
      ArrowRight: [0, 1],
      ArrowUp: [-1, 0],
      ArrowDown: [1, 0],
    };
    const delta = deltas[e.key];
    if (!delta) return;
    e.preventDefault();
    move(r + delta[0], c + delta[1]);
  };
  if (yLabels.length === 0 || xLabels.length === 0) return null;
  const fmt = (v: number | null) => (v === null ? "—" : formatValue(v));
  return (
    <div>
      <div role="grid">
        {yLabels.map((y, r) => (
          <div role="row" key={y} className="flex gap-px">
            <span
              aria-hidden
              className="w-16 shrink-0 truncate pr-2 text-right text-[11px] tabular-nums text-[var(--muted-foreground)]"
            >
              {y}
            </span>
            {xLabels.map((x, c) => {
              const v = values[r]?.[c] ?? null;
              const strength = shade(v);
              const focused = active ? active.r === r && active.c === c : r === 0 && c === 0;
              return (
                <div
                  key={`${r}-${c}`}
                  ref={(el) => {
                    if (el) cellRefs.current.set(`${r}-${c}`, el);
                    else cellRefs.current.delete(`${r}-${c}`);
                  }}
                  role="gridcell"
                  tabIndex={focused ? 0 : -1}
                  aria-label={cellLabel(x, y, v)}
                  title={cellLabel(x, y, v)}
                  className="h-7 min-w-0 flex-1 border border-[var(--background)] focus-visible:relative focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                  style={{
                    backgroundColor:
                      strength > 0
                        ? `color-mix(in srgb, var(--primary) ${strength}%, var(--card))`
                        : "var(--card)",
                  }}
                  onFocus={() => setActive({ r, c })}
                  onBlur={() => setActive((a) => (a?.r === r && a?.c === c ? null : a))}
                  onKeyDown={(e) => onKeyDown(e, r, c)}
                />
              );
            })}
          </div>
        ))}
      </div>
      <div className="mt-1 flex" aria-hidden>
        <span className="w-16 shrink-0" />
        <div className="flex min-w-0 flex-1 gap-px">
          {xLabels.map((x, c) => (
            <span
              key={x}
              className={`min-w-0 flex-1 overflow-hidden text-center text-[11px] tabular-nums text-[var(--muted-foreground)] ${c % 2 === 1 ? "max-sm:invisible" : ""}`}
            >
              {x}
            </span>
          ))}
        </div>
      </div>
      {hasScale && (
        <div className="mt-2 flex items-center gap-2 text-[11px] text-[var(--muted-foreground)]">
          <span
            aria-hidden
            className="h-2.5 w-16 rounded-[var(--radius)] border border-[var(--border)]"
            style={{
              background:
                "linear-gradient(to right, color-mix(in srgb, var(--primary) 15%, var(--card)), var(--primary))",
            }}
          />
          <span className="tabular-nums">
            {formatValue(min)} to {formatValue(max)}
          </span>
          <span>{t("legendDarker")}</span>
        </div>
      )}
      <table className="sr-only">
        <caption>
          {yName} by {xName}
        </caption>
        <thead>
          <tr>
            <th scope="col">{yName}</th>
            {xLabels.map((x) => (
              <th key={x} scope="col">
                {x}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {yLabels.map((y, r) => (
            <tr key={y}>
              <th scope="row">{y}</th>
              {xLabels.map((x, c) => (
                <td key={x}>{fmt(values[r]?.[c] ?? null)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
