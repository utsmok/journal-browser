"use client";

import * as React from "react";

import { ABSTRACTION_ORDER, abstractionColor } from "@/components/mapper/map/colors";
import { downloadSvg } from "@/components/mapper/map/downloads";
import { Segmented } from "@/components/mapper/map/segmented";
import type { Abstraction, Method } from "@/components/mapper/map/types";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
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

const W = 940;
const H = 560;
const MARGIN = { top: 14, right: 16, bottom: 38, left: 56 };
const PW = W - MARGIN.left - MARGIN.right;
const PH = H - MARGIN.top - MARGIN.bottom;
const X_MIN = -6; // log10 m
const X_MAX = 3;
const Y_MIN = -3; // log10 s
const Y_MAX = 8;

const X_TICKS: [number, string][] = [
  [1e-6, "1 µm"],
  [1e-5, "10 µm"],
  [1e-4, "100 µm"],
  [1e-3, "1 mm"],
  [1e-2, "1 cm"],
  [1e-1, "10 cm"],
  [1, "1 m"],
  [10, "10 m"],
  [100, "100 m"],
];
const Y_TICKS: [number, string][] = [
  [1e-3, "1 ms"],
  [1, "1 s"],
  [60, "1 min"],
  [3600, "1 h"],
  [86400, "1 day"],
  [604800, "1 week"],
  [2.6e6, "1 month"],
  [3.15e7, "1 year"],
];
const VIEW_OPTIONS: { value: "chart" | "table"; label: string }[] = [
  { value: "chart", label: "Chart" },
  { value: "table", label: "Comparison table" },
];

/** Capability notes the spec may carry per row, with readable labels.
 * Unknown keys render with their raw key. */
const NOTE_LABELS: Record<string, string> = {
  realBlood: "Real blood",
  artificialDevice: "Artificial device",
  livingOrgans: "Living organs",
  cfdValidation: "Validation role",
  note: "Note",
};

type Range = { lo: number; hi: number; source: "spec" | "measured" } | null;

function methodRange(m: Method, kind: "length" | "time"): Range {
  const hand = m.scale?.[kind];
  if (hand && hand[1] > hand[0] && hand[0] > 0) {
    return { lo: hand[0], hi: hand[1], source: "spec" };
  }
  const measured = m.measured?.[kind];
  if (measured && measured.hi > measured.lo && measured.lo > -300) {
    return { lo: 10 ** measured.lo, hi: 10 ** measured.hi, source: "measured" };
  }
  return null;
}

function formatRange(range: Range, kind: "length" | "time"): string {
  if (!range) return "not measured";
  const fmtLen = (m: number) => {
    if (m < 1e-3) return `${Math.round(m * 1e6)} µm`;
    if (m < 1e-2) return `${Number((m * 1e3).toFixed(1))} mm`;
    if (m < 1) return `${Number((m * 1e2).toFixed(1))} cm`;
    return `${Number(m.toFixed(1))} m`;
  };
  const fmtTime = (s: number) => {
    if (s < 1) return `${Math.round(s * 1000)} ms`;
    if (s < 60) return `${Number(s.toFixed(1))} s`;
    if (s < 3600) return `${Math.round(s / 60)} min`;
    if (s < 86400) return `${Math.round(s / 3600)} h`;
    if (s < 2.6e6) return `${Math.round(s / 86400)} d`;
    if (s < 3.15e7) return `${Math.round(s / 2.6e6)} mo`;
    return `${Math.round(s / 3.15e7)} yr`;
  };
  const fn = kind === "length" ? fmtLen : fmtTime;
  return `${fn(range.lo)} to ${fn(range.hi)}`;
}

function noteEntries(m: Method): { key: string; label: string; value: string; src?: string[] }[] {
  const notes = m.notes ?? {};
  const out: { key: string; label: string; value: string; src?: string[] }[] = [];
  for (const [key, value] of Object.entries(notes)) {
    if (key === "src") {
      if (Array.isArray(value) && value.length > 0) {
        out.push({ key, label: "Sources", value: "", src: value.map(String) });
      }
      continue;
    }
    if (value === null || value === undefined || value === "") continue;
    out.push({ key, label: NOTE_LABELS[key] ?? key, value: String(value) });
  }
  return out;
}

/** Log-length × log-time coverage of every approach, from hand-set spec
 * ranges where present and measured abstract statistics otherwise, with a
 * structured comparison table. */
export function ScaleMap({
  methods,
  onFilterMap,
}: {
  methods: Method[];
  onFilterMap: (methodId: string) => void;
}) {
  const [view, setView] = React.useState<"chart" | "table">("chart");
  const [hovered, setHovered] = React.useState<string | null>(null);
  const [selected, setSelected] = React.useState<string | null>(null);
  const [abstractionFilter, setAbstractionFilter] = React.useState<Abstraction | null>(null);
  // Axis narrowing, off by default: both domains span the full range until
  // the user moves the sliders.
  const [xDomain, setXDomain] = React.useState<[number, number]>([X_MIN, X_MAX]);
  const [yDomain, setYDomain] = React.useState<[number, number]>([Y_MIN, Y_MAX]);
  const svgRef = React.useRef<SVGSVGElement>(null);

  const domainOff =
    xDomain[0] === X_MIN && xDomain[1] === X_MAX && yDomain[0] === Y_MIN && yDomain[1] === Y_MAX;
  // Scale formulas over the live domain (log10 m by log10 s).
  const pxDomain = (meters: number) =>
    MARGIN.left + ((Math.log10(meters) - xDomain[0]) / (xDomain[1] - xDomain[0])) * PW;
  const pyDomain = (secs: number) =>
    MARGIN.top + ((yDomain[1] - Math.log10(secs)) / (yDomain[1] - yDomain[0])) * PH;

  const activeId = hovered ?? selected;
  const active = methods.find((m) => m.id === activeId) ?? null;
  const drawn = methods.filter((m) => methodRange(m, "length") && methodRange(m, "time"));

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <Segmented value={view} options={VIEW_OPTIONS} onChange={setView} label="Scale map view" />
        {view === "chart" && (
          <Button
            variant="outline"
            size="sm"
            onClick={() => downloadSvg(svgRef.current, "map-scales.svg")}
          >
            Download SVG
          </Button>
        )}
      </div>

      {view === "chart" ? (
        <div className="grid gap-4 min-[1024px]:grid-cols-[minmax(0,1fr)_320px]">
          <div>
            <svg
              ref={svgRef}
              viewBox={`0 0 ${W} ${H}`}
              className="w-full"
              role="group"
              aria-label="Approaches by length and time scale"
            >
              {X_TICKS.filter(
                ([m]) => Math.log10(m) >= xDomain[0] && Math.log10(m) <= xDomain[1],
              ).map(([value, label]) => (
                <line
                  key={`gx-${label}`}
                  x1={pxDomain(value)}
                  y1={MARGIN.top}
                  x2={pxDomain(value)}
                  y2={MARGIN.top + PH}
                  stroke="currentColor"
                  strokeOpacity={0.07}
                />
              ))}
              {Y_TICKS.filter(
                ([s]) => Math.log10(s) >= yDomain[0] && Math.log10(s) <= yDomain[1],
              ).map(([value, label]) => (
                <line
                  key={`gy-${label}`}
                  x1={MARGIN.left}
                  y1={pyDomain(value)}
                  x2={MARGIN.left + PW}
                  y2={pyDomain(value)}
                  stroke="currentColor"
                  strokeOpacity={0.07}
                />
              ))}

              <line
                x1={MARGIN.left}
                y1={MARGIN.top + PH}
                x2={MARGIN.left + PW}
                y2={MARGIN.top + PH}
                stroke="currentColor"
                strokeOpacity={0.4}
              />
              <line
                x1={MARGIN.left}
                y1={MARGIN.top}
                x2={MARGIN.left}
                y2={MARGIN.top + PH}
                stroke="currentColor"
                strokeOpacity={0.4}
              />
              {X_TICKS.filter(
                ([m]) => Math.log10(m) >= xDomain[0] && Math.log10(m) <= xDomain[1],
              ).map(([value, label]) => (
                <text
                  key={label}
                  x={pxDomain(value)}
                  y={MARGIN.top + PH + 16}
                  textAnchor="middle"
                  fontSize={11}
                  fill="currentColor"
                  fillOpacity={0.75}
                >
                  {label}
                </text>
              ))}
              {Y_TICKS.filter(
                ([s]) => Math.log10(s) >= yDomain[0] && Math.log10(s) <= yDomain[1],
              ).map(([value, label]) => (
                <text
                  key={label}
                  x={MARGIN.left - 6}
                  y={pyDomain(value) + 4}
                  textAnchor="end"
                  fontSize={11}
                  fill="currentColor"
                  fillOpacity={0.75}
                >
                  {label}
                </text>
              ))}
              <text
                x={MARGIN.left + PW / 2}
                y={H - 4}
                textAnchor="middle"
                fontSize={11}
                fill="currentColor"
                fillOpacity={0.75}
              >
                Typical length scale
              </text>
              <text
                x={12}
                y={MARGIN.top + PH / 2}
                fontSize={11}
                fill="currentColor"
                fillOpacity={0.75}
                transform={`rotate(-90 12 ${MARGIN.top + PH / 2})`}
                textAnchor="middle"
              >
                Typical run time
              </text>

              {drawn.map((m) => {
                const length = methodRange(m, "length")!;
                const time = methodRange(m, "time")!;
                const color = abstractionColor(m.abstraction);
                const x = pxDomain(length.lo);
                const y = pyDomain(time.hi);
                const width = Math.max(2, pxDomain(length.hi) - x);
                const height = Math.max(2, pyDomain(time.lo) - y);
                const isActive = m.id === activeId;
                const dimmed = abstractionFilter !== null && m.abstraction !== abstractionFilter;
                return (
                  <g key={m.id} style={{ opacity: dimmed ? 0.18 : 1 }}>
                    <rect
                      x={x}
                      y={y}
                      width={width}
                      height={height}
                      fill={color}
                      fillOpacity={isActive ? 0.34 : 0.16}
                      stroke={color}
                      strokeDasharray={
                        time.source === "measured" || length.source === "measured"
                          ? "5 3"
                          : undefined
                      }
                      strokeWidth={isActive ? 2.5 : 1.5}
                      tabIndex={0}
                      aria-label={`${m.label} (${m.abstraction}): ${formatInt(m.total)} papers in the map scope, ${formatInt(m.all_total)} in all of OpenAlex${m.inst_total !== null ? `, ${formatInt(m.inst_total)} home` : ""}.`}
                      className="cursor-pointer focus-visible:outline-none"
                      onMouseEnter={() => setHovered(m.id)}
                      onMouseLeave={() => setHovered(null)}
                      onFocus={() => setHovered(m.id)}
                      onBlur={() => setHovered(null)}
                      onClick={() => setSelected((s) => (s === m.id ? null : m.id))}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setSelected((s) => (s === m.id ? null : m.id));
                        }
                      }}
                    />
                    <text
                      x={x + 5}
                      y={y + 13}
                      fontSize={10.5}
                      fontWeight={isActive ? 700 : 500}
                      fill="currentColor"
                      stroke="var(--background)"
                      strokeWidth={3}
                      strokeLinejoin="round"
                      paintOrder="stroke"
                      className="pointer-events-none"
                    >
                      {m.short}
                    </text>
                  </g>
                );
              })}
            </svg>

            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <span className="mr-1 text-xs text-[var(--muted-foreground)]">Filter layer:</span>
              {ABSTRACTION_ORDER.map((a) => {
                const pressed = abstractionFilter === a;
                return (
                  <button
                    key={a}
                    type="button"
                    aria-pressed={pressed}
                    onClick={() => setAbstractionFilter((cur) => (cur === a ? null : a))}
                    className={cn(
                      "inline-flex min-h-11 items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs min-[1024px]:min-h-0",
                      pressed
                        ? "border-[var(--primary)] bg-[var(--primary)] text-[var(--primary-foreground)]"
                        : "border-[var(--border)] text-[var(--muted-foreground)] hover:bg-[var(--muted)]",
                    )}
                  >
                    <span
                      aria-hidden
                      className="size-2.5 rounded-sm"
                      style={{ backgroundColor: abstractionColor(a) }}
                    />
                    {a}
                  </button>
                );
              })}
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
              <span className="text-[var(--muted-foreground)]">Axis range</span>
              <label className="flex items-center gap-1.5 text-[var(--muted-foreground)]">
                <span>Length from</span>
                <input
                  type="range"
                  min={X_MIN}
                  max={X_MAX}
                  step={0.25}
                  value={xDomain[0]}
                  onChange={(e) =>
                    setXDomain(([, hi]) => [Math.min(Number(e.target.value), hi), hi])
                  }
                  aria-valuetext={`${xDomain[0]} log10 metres`}
                  className="w-28 accent-[var(--primary)]"
                />
                <output className="w-10 tabular-nums">{xDomain[0]}</output>
              </label>
              <label className="flex items-center gap-1.5 text-[var(--muted-foreground)]">
                <span>to</span>
                <input
                  type="range"
                  min={X_MIN}
                  max={X_MAX}
                  step={0.25}
                  value={xDomain[1]}
                  onChange={(e) => setXDomain(([lo]) => [lo, Math.max(Number(e.target.value), lo)])}
                  aria-valuetext={`${xDomain[1]} log10 metres`}
                  className="w-28 accent-[var(--primary)]"
                />
                <output className="w-10 tabular-nums">{xDomain[1]}</output>
              </label>
              <label className="flex items-center gap-1.5 text-[var(--muted-foreground)]">
                <span>Run time from</span>
                <input
                  type="range"
                  min={Y_MIN}
                  max={Y_MAX}
                  step={0.25}
                  value={yDomain[0]}
                  onChange={(e) =>
                    setYDomain(([, hi]) => [Math.min(Number(e.target.value), hi), hi])
                  }
                  aria-valuetext={`${yDomain[0]} log10 seconds`}
                  className="w-28 accent-[var(--primary)]"
                />
                <output className="w-10 tabular-nums">{yDomain[0]}</output>
              </label>
              <label className="flex items-center gap-1.5 text-[var(--muted-foreground)]">
                <span>to</span>
                <input
                  type="range"
                  min={Y_MIN}
                  max={Y_MAX}
                  step={0.25}
                  value={yDomain[1]}
                  onChange={(e) => setYDomain(([lo]) => [lo, Math.max(Number(e.target.value), lo)])}
                  aria-valuetext={`${yDomain[1]} log10 seconds`}
                  className="w-28 accent-[var(--primary)]"
                />
                <output className="w-10 tabular-nums">{yDomain[1]}</output>
              </label>
              {!domainOff && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  onClick={() => {
                    setXDomain([X_MIN, X_MAX]);
                    setYDomain([Y_MIN, Y_MAX]);
                  }}
                >
                  Full range
                </Button>
              )}
            </div>
            <p className="mt-2 max-w-prose text-xs text-[var(--muted-foreground)]">
              Solid frames are hand-set ranges from the spec; dashed frames are measured
              interquartile ranges from the stored abstracts. Hover, focus, or click any rectangle
              to inspect its capabilities and counts.
            </p>
          </div>

          <Card className="self-start">
            <CardContent className="pt-6 text-sm">
              {active ? (
                <>
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-sm font-semibold">{active.label}</h3>
                    {selected && (
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-auto px-2 py-0.5 text-xs"
                        onClick={() => setSelected(null)}
                      >
                        Reset
                      </Button>
                    )}
                  </div>
                  <p className="mt-1 flex items-center gap-1.5 text-xs text-[var(--muted-foreground)]">
                    <span
                      aria-hidden
                      className="size-2.5 rounded-full"
                      style={{ backgroundColor: abstractionColor(active.abstraction) }}
                    />
                    {active.abstraction} · {formatRange(methodRange(active, "length"), "length")} ·{" "}
                    {formatRange(methodRange(active, "time"), "time")}
                  </p>
                  {noteEntries(active).length > 0 && (
                    <dl className="mt-3 space-y-1.5 text-xs">
                      {noteEntries(active).map((entry) => (
                        <div key={entry.key} className="flex justify-between gap-3">
                          <dt className="shrink-0 text-[var(--muted-foreground)]">{entry.label}</dt>
                          <dd className="text-right font-medium">
                            {entry.src
                              ? entry.src.map((url, i) => (
                                  <React.Fragment key={url}>
                                    {i > 0 && ", "}
                                    <a
                                      href={url}
                                      target="_blank"
                                      rel="noreferrer"
                                      className="text-[var(--primary-text)] underline-offset-2 hover:underline"
                                    >
                                      [{i + 1}]
                                    </a>
                                  </React.Fragment>
                                ))
                              : entry.value}
                          </dd>
                        </div>
                      ))}
                    </dl>
                  )}
                  <dl className="mt-3 space-y-1 border-t border-[var(--border)] pt-3 text-xs">
                    <div className="flex justify-between gap-2">
                      <dt>In this map</dt>
                      <dd className="tabular-nums">{formatInt(active.total)}</dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt>All of OpenAlex</dt>
                      <dd className="tabular-nums">{formatInt(active.all_total)}</dd>
                    </div>
                    {active.inst_total !== null && (
                      <div className="flex justify-between gap-2">
                        <dt>Home institution</dt>
                        <dd className="tabular-nums">{formatInt(active.inst_total)}</dd>
                      </div>
                    )}
                  </dl>
                  <div className="mt-3 border-t border-[var(--border)] pt-3">
                    <Button variant="outline" size="sm" onClick={() => onFilterMap(active.id)}>
                      Show in literature map
                    </Button>
                  </div>
                </>
              ) : (
                <div className="space-y-3 text-xs text-[var(--muted-foreground)]">
                  <h3 className="text-sm font-semibold text-[var(--foreground)]">
                    Scale coverage of the approaches
                  </h3>
                  <p className="leading-relaxed">
                    Each rectangle spans the lengths and run times an approach works at. Regions no
                    rectangle covers are combinations the field has not demonstrated, and the gap
                    matrix shows which of those cells hold fewer papers than the publication habits
                    of the field predict.
                  </p>
                  <p className="leading-relaxed">
                    Ranges come from the map specification where the team set them by hand, and
                    otherwise from the quantities the build measured in the stored abstracts.
                  </p>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      ) : (
        <div
          tabIndex={0}
          role="region"
          aria-label="Structured comparison of research approaches"
          className="overflow-x-auto rounded-[var(--radius)] border border-[var(--border)]"
        >
          <Table className="min-w-[760px]">
            <TableHeader>
              <TableRow>
                <TableHead>Approach</TableHead>
                <TableHead>Layer</TableHead>
                <TableHead>Length scale</TableHead>
                <TableHead>Run time</TableHead>
                {NOTE_LABELS_ENTRIES.filter((k) => methods.some((m) => m.notes?.[k] != null)).map(
                  (k) => (
                    <TableHead key={k}>{NOTE_LABELS[k]}</TableHead>
                  ),
                )}
                <TableHead className="text-right">Papers (home)</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {methods.map((m) => (
                <TableRow key={m.id}>
                  <TableCell className="font-medium">{m.label}</TableCell>
                  <TableCell className="whitespace-nowrap text-xs">
                    <span
                      aria-hidden
                      className="mr-1.5 inline-block size-2.5 rounded-full align-middle"
                      style={{ backgroundColor: abstractionColor(m.abstraction) }}
                    />
                    {m.abstraction}
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-xs text-[var(--muted-foreground)]">
                    {formatRange(methodRange(m, "length"), "length")}
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-xs text-[var(--muted-foreground)]">
                    {formatRange(methodRange(m, "time"), "time")}
                  </TableCell>
                  {NOTE_LABELS_ENTRIES.filter((k) =>
                    methods.some((mm) => mm.notes?.[k] != null),
                  ).map((k) => (
                    <TableCell key={k} className="text-xs">
                      {m.notes?.[k] != null ? String(m.notes[k]) : "–"}
                    </TableCell>
                  ))}
                  <TableCell className="whitespace-nowrap text-right text-xs tabular-nums">
                    {formatInt(m.total)}
                    {m.inst_total !== null ? ` (${formatInt(m.inst_total)})` : ""}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  );
}

const NOTE_LABELS_ENTRIES = Object.keys(NOTE_LABELS);
