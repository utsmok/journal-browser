"use client";

import * as React from "react";

import { EyeOff, Undo2 } from "lucide-react";
import { ABSTRACTION_ORDER, abstractionColor } from "@/components/mapper/map/colors";
import { isBenchRow, largestBenchDeficit, verdictLabel } from "@/components/mapper/map/attention";
import { Segmented } from "@/components/mapper/map/segmented";
import type { Cell, Method, Overrides, Target, Verdict } from "@/components/mapper/map/types";
import { verdictFor, type Curation, type GapRules } from "@/lib/mapper/curation";
import { Input } from "@/components/ui/input";
import { Table } from "@/components/ui/table";
import { formatInt } from "@/lib/format";
import { cn } from "@/lib/utils";

type Metric = "total" | "attention";

const METRIC_OPTIONS: { value: Metric; label: string }[] = [
  { value: "total", label: "All papers" },
  { value: "attention", label: "Gap verdicts" },
];

const MAX_D = 26;

function circleD(value: number, max: number) {
  if (value <= 0 || max <= 0) return 0;
  const frac = Math.log10(1 + value) / Math.log10(1 + max);
  return Math.max(4, Math.round(Math.sqrt(frac) * MAX_D));
}

function compactInt(n: number): string {
  if (n >= 10000) return `${Math.round(n / 1000)}k`;
  if (n >= 1000) return `${(n / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return String(n);
}

function TrendSparkline({ years, color }: { years: Record<string, number>; color: string }) {
  const entries = Object.entries(years)
    .map(([year, count]) => [Number(year), count] as const)
    .filter(([year]) => Number.isFinite(year))
    .sort((a, b) => a[0] - b[0]);
  const vals = entries.map(([, v]) => v);
  const max = Math.max(1, ...vals);
  const w = 52;
  const h = 16;
  const pts =
    vals.length > 1
      ? vals
          .map((v, i) => {
            const x = (i / (vals.length - 1)) * w;
            const y = h - 2 - (v / max) * (h - 4);
            return `${x.toFixed(1)},${y.toFixed(1)}`;
          })
          .join(" ")
      : `0,${h - 2} ${w},${h - 2}`;
  return (
    <svg
      width={w}
      height={h}
      viewBox={`0 0 ${w} ${h}`}
      aria-hidden
      className="inline-block shrink-0 align-middle opacity-80"
    >
      <polyline fill="none" stroke={color} strokeWidth={1.5} points={pts} />
    </svg>
  );
}

export function GapMatrix({
  methods,
  targets,
  cells,
  overrides,
  rules,
  gapPapers,
  hasInstitution,
  curation,
  onCuration,
  onCalibrationChange,
  onOpenCell,
  onFilterMap,
}: {
  methods: Method[];
  targets: Target[];
  cells: Cell[];
  overrides: Overrides;
  rules: { min_expected: number; deficit_ratio: number; surplus_ratio: number };
  gapPapers: number;
  hasInstitution: boolean;
  curation: Curation;
  onCuration: (next: Curation) => void;
  onCalibrationChange: (patch: Partial<GapRules>) => void;
  onOpenCell: (method: Method, target: Target, cell: Cell) => void;
  onFilterMap: (methodId?: string, targetId?: string) => void;
}) {
  const [metric, setMetric] = React.useState<Metric>("total");
  const [showInst, setShowInst] = React.useState(true);
  const [showCounts, setShowCounts] = React.useState(true);
  const scrollRegionRef = React.useRef<HTMLDivElement>(null);
  const stickyHeaderRef = React.useRef<HTMLTableCellElement>(null);
  // Live verdict rules: the build's rules until the user edits them here.
  const [draftRules, setDraftRules] = React.useState<GapRules>(rules);
  React.useEffect(() => {
    setDraftRules(rules);
  }, [rules]);

  React.useEffect(() => {
    const header = stickyHeaderRef.current;
    const region = scrollRegionRef.current;
    if (!header || !region) return;

    const update = (entries?: ResizeObserverEntry[]) => {
      const entry = entries?.[0];
      const boxWidth = entry?.borderBoxSize?.[0]?.inlineSize ?? entry?.contentRect?.width;
      const rectWidth = header.getBoundingClientRect().width;
      const width = Math.ceil(rectWidth > 0 ? rectWidth : (boxWidth ?? 0));
      if (width > 0) {
        region.style.setProperty("--matrix-sticky-col-width", `${width + 8}px`);
      }
    };

    update();

    let ro: ResizeObserver | undefined;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(update);
      ro.observe(header);
    }

    return () => {
      ro?.disconnect();
      region.style.removeProperty("--matrix-sticky-col-width");
    };
  }, []);

  const liveVerdict = (cell: Cell) => verdictFor(cell.total, cell.expected, draftRules);

  const hiddenRows = React.useMemo(() => curation.matrix?.hiddenRows ?? [], [curation.matrix]);
  const hiddenCols = React.useMemo(() => curation.matrix?.hiddenCols ?? [], [curation.matrix]);
  const setMatrixCuration = (patch: { hiddenRows?: string[]; hiddenCols?: string[] }) => {
    onCuration({ ...curation, matrix: { ...curation.matrix, ...patch } });
  };
  const toggleAxis = (which: "hiddenRows" | "hiddenCols", id: string) => {
    const current = which === "hiddenRows" ? hiddenRows : hiddenCols;
    const next = current.includes(id) ? current.filter((v) => v !== id) : [...current, id];
    setMatrixCuration({ [which]: next });
  };

  const dismissed = React.useMemo(
    () =>
      new Set(
        Object.entries(overrides)
          .filter(([, o]) => o.dismissed)
          .map(([key]) => key),
      ),
    [overrides],
  );

  const cellMap = React.useMemo(
    () => new Map(cells.map((c) => [`${c.m}|${c.t}`, c] as const)),
    [cells],
  );
  const maxV = React.useMemo(() => Math.max(0, ...cells.map((c) => c.total)), [cells]);

  const visibleTargets = targets.filter((t) => !hiddenCols.includes(t.id));
  const devices = visibleTargets.filter((t) => t.kind === "device");
  const organs = visibleTargets.filter((t) => t.kind === "organ");
  const grouped = React.useMemo(
    () =>
      ABSTRACTION_ORDER.map((abstraction) => ({
        abstraction,
        methods: methods.filter((m) => m.abstraction === abstraction && !hiddenRows.includes(m.id)),
      })).filter((g) => g.methods.length > 0),
    [methods, hiddenRows],
  );
  const hiddenRowNames = methods
    .filter((m) => hiddenRows.includes(m.id))
    .map((m) => ({ id: m.id, label: m.label }));
  const hiddenColNames = targets
    .filter((t) => hiddenCols.includes(t.id))
    .map((t) => ({ id: t.id, label: t.label }));

  const example = React.useMemo(
    () => largestBenchDeficit(methods, targets, cells),
    [methods, targets, cells],
  );
  const exampleText = example
    ? `${example.method.label}, for example, holds ${formatInt(example.cell.total)} papers where an even spread would predict ${formatInt(Math.round(example.cell.expected ?? 0))}, so that cell is a deficit.`
    : "";

  const gapText = `Gap: fewer than ${gapPapers} papers, in the in vitro or ex vivo rows.`;
  const verdictText: Record<Verdict, string> = {
    deficit: `Deficit: at most ${draftRules.deficit_ratio} times the expected papers.`,
    surplus: `Surplus: at least ${draftRules.surplus_ratio} times the expected papers.`,
    "as expected": "As expected: between the deficit and surplus thresholds.",
    "not judged": `Not judged: fewer than ${draftRules.min_expected} expected papers, too few for a fair comparison.`,
  };

  const cellText = (method: Method, target: Target, cell: Cell | undefined) => {
    if (!cell) return "";
    const isDismissed = dismissed.has(cell.key);
    const verdict = liveVerdict(cell);
    const start = `${method.label} and ${target.label}: ${formatInt(cell.total)} ${cell.total === 1 ? "paper" : "papers"}`;
    const inst = cell.inst === null ? "" : `, ${formatInt(cell.inst)} from the home institution`;
    const label = verdictLabel({ gap: cell.gap, verdict }, isDismissed);
    const expected =
      cell.expected === null ? "" : `, ${formatInt(Math.round(cell.expected))} expected`;
    const verdictPart = label ? ` ${label}.` : verdict ? ` ${verdict}.` : ".";
    return `${start}${inst}${expected}${verdictPart}${isDismissed ? " Gap dismissed." : ""}`;
  };

  return (
    <div>
      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">
        <Segmented
          value={metric}
          options={METRIC_OPTIONS}
          onChange={setMetric}
          label="Cell value"
        />
        {hasInstitution && (
          <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--muted-foreground)]">
            <input
              type="checkbox"
              checked={showInst}
              onChange={(e) => setShowInst(e.target.checked)}
              className="size-4 accent-[var(--primary)]"
            />
            Show institution ring
          </label>
        )}
        <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--muted-foreground)]">
          <input
            type="checkbox"
            checked={showCounts}
            onChange={(e) => setShowCounts(e.target.checked)}
            className="size-4 accent-[var(--primary)]"
          />
          Show counts
        </label>
        {(
          [
            ["min_expected", "Min expected"],
            ["deficit_ratio", "Deficit ratio"],
            ["surplus_ratio", "Surplus ratio"],
          ] as const
        ).map(([key, label]) => (
          <label
            key={key}
            className="flex items-center gap-1.5 text-xs text-[var(--muted-foreground)]"
          >
            <span>{label}</span>
            <Input
              type="number"
              min={0}
              step={key === "min_expected" ? 1 : 0.1}
              value={draftRules[key]}
              onChange={(e) => {
                const value = Number(e.target.value);
                if (!Number.isFinite(value) || value < 0) return;
                const next = { ...draftRules, [key]: value };
                setDraftRules(next);
                onCalibrationChange({ [key]: value });
              }}
              aria-label={label}
              className="h-8 w-16 px-1.5 py-0.5 text-xs"
            />
          </label>
        ))}
      </div>

      <div
        ref={scrollRegionRef}
        tabIndex={0}
        role="region"
        aria-label="Approach by target gap matrix"
        className="mt-3 overflow-x-auto scroll-pl-44 rounded-[var(--radius)] border border-[var(--border)]"
        style={{ scrollPaddingLeft: "var(--matrix-sticky-col-width, 11rem)" }}
      >
        <Table className="min-w-[720px]">
          <thead>
            <tr>
              <th
                ref={stickyHeaderRef}
                scope="col"
                rowSpan={2}
                className="sticky left-0 z-10 border-r border-[var(--border)] bg-[var(--card)] px-2 text-left align-bottom text-xs font-semibold text-[var(--muted-foreground)]"
              >
                Approach
              </th>
              {devices.length > 0 && (
                <th
                  scope="colgroup"
                  colSpan={devices.length}
                  className="pb-1 text-center text-xs font-semibold"
                >
                  Devices
                </th>
              )}
              {organs.length > 0 && (
                <th
                  scope="colgroup"
                  colSpan={organs.length}
                  className="border-l border-[var(--border)] pb-1 text-center text-xs font-semibold"
                >
                  Organs
                </th>
              )}
              <th
                scope="col"
                rowSpan={2}
                className="border-l border-[var(--border)] px-2 text-right align-bottom text-xs font-semibold text-[var(--muted-foreground)]"
              >
                Papers in scope · trend
              </th>
            </tr>
            <tr className="border-b border-[var(--border)]">
              {visibleTargets.map((t, idx) => (
                <th
                  key={t.id}
                  scope="col"
                  className={cn(
                    "w-[78px] px-1 pb-2 align-bottom text-center text-[11px] font-medium leading-tight text-[var(--muted-foreground)]",
                    idx === devices.length &&
                      devices.length > 0 &&
                      "border-l border-[var(--border)]",
                  )}
                >
                  <span className="flex items-center justify-center gap-0.5">
                    <button
                      type="button"
                      onClick={() => onFilterMap(undefined, t.id)}
                      aria-label={`${t.label} (filter literature map)`}
                      className="cursor-pointer rounded px-1 py-0.5 hover:bg-[var(--muted)] hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                    >
                      {t.label}
                    </button>
                    <button
                      type="button"
                      aria-label={`Hide column ${t.label}`}
                      className="flex size-5 cursor-pointer items-center justify-center rounded text-[var(--muted-foreground)] opacity-60 hover:bg-[var(--muted)] hover:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                      onClick={() => toggleAxis("hiddenCols", t.id)}
                    >
                      <EyeOff aria-hidden className="size-3" />
                    </button>
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {grouped.map(({ abstraction, methods: groupMethods }) => (
              <React.Fragment key={abstraction}>
                <tr>
                  <td
                    colSpan={targets.length + 2}
                    className="bg-[var(--muted)] px-2 py-1 text-xs font-semibold"
                  >
                    <span
                      aria-hidden
                      className="mr-2 inline-block size-2.5 rounded-full align-middle"
                      style={{ backgroundColor: abstractionColor(abstraction) }}
                    />
                    {abstraction}
                  </td>
                </tr>
                {groupMethods.map((m) => {
                  const benchRow = isBenchRow(m.abstraction);
                  return (
                    <tr key={m.id} className="border-b border-[var(--border)] last:border-b-0">
                      <th
                        scope="row"
                        className="sticky left-0 z-10 border-r border-[var(--border)] bg-[var(--card)] px-2 py-1 text-left align-middle text-xs font-medium"
                        style={{ borderLeft: `4px solid ${abstractionColor(m.abstraction)}` }}
                      >
                        <span className="flex items-center gap-0.5">
                          <button
                            type="button"
                            onClick={() => onFilterMap(m.id, undefined)}
                            aria-label={`${m.label} (filter literature map)`}
                            className="cursor-pointer text-left hover:text-[var(--primary-text)] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                          >
                            {m.label}
                          </button>
                          <button
                            type="button"
                            aria-label={`Hide row ${m.label}`}
                            className="flex size-5 cursor-pointer items-center justify-center rounded text-[var(--muted-foreground)] opacity-60 hover:bg-[var(--muted)] hover:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                            onClick={() => toggleAxis("hiddenRows", m.id)}
                          >
                            <EyeOff aria-hidden className="size-3" />
                          </button>
                        </span>
                      </th>
                      {visibleTargets.map((t, idx) => {
                        const cell = cellMap.get(`${m.id}|${t.id}`);
                        return (
                          <td
                            key={t.id}
                            className={cn(
                              "p-0.5 text-center",
                              idx === devices.length &&
                                devices.length > 0 &&
                                "border-l border-[var(--border)]",
                            )}
                          >
                            <button
                              type="button"
                              onClick={() => cell && onOpenCell(m, t, cell)}
                              aria-label={cellText(m, t, cell)}
                              title={cellText(m, t, cell)}
                              className="mx-auto flex min-h-11 w-full min-w-11 cursor-pointer items-center justify-center rounded-[var(--radius)] hover:bg-[var(--muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[1024px]:min-h-10"
                            >
                              <CellValue
                                cell={cell}
                                verdict={cell ? liveVerdict(cell) : null}
                                color={abstractionColor(m.abstraction)}
                                benchRow={benchRow}
                                dismissed={cell ? dismissed.has(cell.key) : false}
                                maxV={maxV}
                                metric={metric}
                                showInst={showInst}
                                showCounts={showCounts}
                              />
                            </button>
                          </td>
                        );
                      })}
                      <td className="whitespace-nowrap border-l border-[var(--border)] px-2 text-right text-xs tabular-nums text-[var(--muted-foreground)]">
                        <div className="inline-flex items-center gap-2">
                          <span>
                            {formatInt(m.total)}
                            {m.inst_total !== null ? ` · ${formatInt(m.inst_total)} home` : ""}
                          </span>
                          <TrendSparkline years={m.years} color={abstractionColor(m.abstraction)} />
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </React.Fragment>
            ))}
            <tr className="border-t-2 border-[var(--border)]">
              <th
                scope="row"
                className="sticky left-0 z-10 border-r border-[var(--border)] bg-[var(--card)] px-2 py-1 text-left text-xs font-semibold"
              >
                Total in OpenAlex
              </th>
              {visibleTargets.map((t, idx) => (
                <td
                  key={t.id}
                  className={cn(
                    "px-1 py-1 text-center text-xs tabular-nums text-[var(--muted-foreground)]",
                    idx === devices.length &&
                      devices.length > 0 &&
                      "border-l border-[var(--border)]",
                  )}
                >
                  {formatInt(t.total)}
                </td>
              ))}
              <td className="border-l border-[var(--border)]" />
            </tr>
          </tbody>
        </Table>
      </div>

      {(hiddenRowNames.length > 0 || hiddenColNames.length > 0) && (
        <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-[var(--muted-foreground)]">
          <span>Hidden axes:</span>
          {hiddenRowNames.map((m) => (
            <span
              key={m.id}
              className="flex items-center gap-1 rounded-full border border-dashed border-[var(--border)] px-2 py-0.5"
            >
              row {m.label}
              <button
                type="button"
                aria-label={`Show row ${m.label} again`}
                className="flex size-5 cursor-pointer items-center justify-center rounded text-[var(--muted-foreground)] hover:bg-[var(--muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                onClick={() => toggleAxis("hiddenRows", m.id)}
              >
                <Undo2 aria-hidden className="size-3" />
              </button>
            </span>
          ))}
          {hiddenColNames.map((t) => (
            <span
              key={t.id}
              className="flex items-center gap-1 rounded-full border border-dashed border-[var(--border)] px-2 py-0.5"
            >
              column {t.label}
              <button
                type="button"
                aria-label={`Show column ${t.label} again`}
                className="flex size-5 cursor-pointer items-center justify-center rounded text-[var(--muted-foreground)] hover:bg-[var(--muted)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
                onClick={() => toggleAxis("hiddenCols", t.id)}
              >
                <Undo2 aria-hidden className="size-3" />
              </button>
            </span>
          ))}
        </div>
      )}

      {metric === "attention" ? (
        <div className="mt-4 space-y-3 text-xs text-[var(--muted-foreground)]">
          <ul className="flex flex-wrap gap-x-6 gap-y-2">
            {[
              gapText,
              verdictText.deficit,
              verdictText.surplus,
              verdictText["as expected"],
              verdictText["not judged"],
            ].map((text) => (
              <li key={text} className="max-w-xs">
                {text}
              </li>
            ))}
          </ul>
          <div className="max-w-prose space-y-2">
            <h3 className="font-semibold text-[var(--foreground)]">
              How the expected count is computed
            </h3>
            <p>
              Each cell is compared with an expected count, the number of papers it would hold if
              approach and target were unrelated. The count assumes that each approach spreads its
              work over the targets in the same proportions as the approaches that are not excluded
              from the baseline (clinical studies by default). {exampleText}
            </p>
            <p>
              A deficit means the field publishes less on a combination than its own habits predict.
              Whether that leaves room for new research, or only shows that the approach does not
              suit the target, is a judgement the counts cannot make. The simulated false deficit
              and surplus rates in the build summary put error bars on those rules.
            </p>
          </div>
        </div>
      ) : (
        <div className="mt-3 max-w-prose space-y-1 text-xs text-[var(--muted-foreground)]">
          <p>
            Circle area follows the count on a log scale.
            {hasInstitution && " The ring marks cells with home-institution papers."} A dashed frame
            marks a gap: fewer than {gapPapers} papers in an in vitro or ex vivo row. Click any row
            or column header to filter the literature map, and a cell to see its papers.
          </p>
        </div>
      )}
    </div>
  );
}

function countStyle(verdict: Verdict | null): string {
  switch (verdict) {
    case "deficit":
      return "bg-[var(--foreground)] font-semibold text-[var(--card)]";
    case "surplus":
      return "bg-[#0072B2]/15 font-semibold text-[#0072B2] dark:text-[#56B4E9]";
    case "as expected":
      return "text-[var(--foreground)]";
    default:
      return "text-[var(--muted-foreground)]";
  }
}

/** A paper count styled by its verdict. A gap adds a dashed frame. */
function Count({
  verdict,
  gap,
  children,
}: {
  verdict: Verdict | null;
  gap: boolean;
  children: React.ReactNode;
}) {
  return (
    <span
      className={cn(
        "inline-flex shrink-0 items-center justify-center text-[11px] font-medium tabular-nums",
        gap
          ? "size-6 rounded-full border border-dashed border-[var(--border)]"
          : "rounded px-1.5 py-0.5",
        countStyle(verdict),
      )}
    >
      {children}
    </span>
  );
}

function CellValue({
  cell,
  verdict,
  color,
  benchRow,
  dismissed,
  maxV,
  metric,
  showInst,
  showCounts,
}: {
  cell: Cell | undefined;
  verdict: Verdict | null;
  color: string;
  benchRow: boolean;
  dismissed: boolean;
  maxV: number;
  metric: Metric;
  showInst: boolean;
  showCounts: boolean;
}) {
  if (!cell) return <span className="text-xs text-[var(--muted-foreground)]">–</span>;
  const gap = cell.gap && benchRow && !dismissed;
  if (metric === "attention") {
    return (
      <span className="inline-flex flex-col items-center gap-0.5">
        <Count verdict={verdict} gap={gap}>
          {formatInt(cell.total)}
        </Count>
        {cell.expected !== null && verdict !== null && verdict !== "not judged" && (
          <span className="text-[10px] leading-none tabular-nums text-[var(--muted-foreground)]">
            of {formatInt(Math.round(cell.expected))}
          </span>
        )}
        <span className="sr-only">{verdictLabel({ gap: cell.gap, verdict }, dismissed)}</span>
      </span>
    );
  }
  const d = circleD(cell.total, maxV);
  const instCount = cell.inst ?? 0;
  return (
    <span className="inline-flex flex-col items-center py-0.5">
      <span
        className={cn(
          "relative inline-flex items-center justify-center",
          gap && "rounded-full border border-dashed border-[var(--border)]",
        )}
        style={{ width: MAX_D + 8, height: MAX_D + 8 }}
      >
        <span
          className="rounded-full"
          style={{ width: d, height: d, backgroundColor: color, opacity: 0.85 }}
        />
        {showInst && instCount > 0 && (
          <span
            aria-hidden
            className="absolute rounded-full border-2 border-[var(--primary)]"
            style={{ width: d + 8, height: d + 8 }}
          />
        )}
      </span>
      {(showCounts || (showInst && instCount > 0)) && (
        <span className="mt-0.5 flex items-center gap-1 text-[10px] leading-none tabular-nums">
          {showCounts && (
            <span className="text-[var(--muted-foreground)]">{compactInt(cell.total)}</span>
          )}
          {showInst && instCount > 0 && (
            <span className="font-semibold text-[var(--primary-text)]">
              ·{compactInt(instCount)}
            </span>
          )}
        </span>
      )}
    </span>
  );
}
