"use client";

/**
 * Timeline of the ranked candidates (DESIGN.md 267-268): x = year, y =
 * links score, dot color by recency band. An alternative view of the
 * same rows as the table, which stays the accessible reference; dots
 * carry their paper in a tooltip and click through to the inspector.
 */

import { RECENT_WINDOW_YEARS } from "@/lib/mapper/scoring";

export type TimelineDatum = {
  work_id: number;
  title: string;
  year: number | null;
  score: number;
  band: "recent" | "foundational" | "unknown";
};

// Theme colors (app/globals.css): recent papers in the primary orange,
// foundational in the secondary navy, unknown year in muted gray.
const BAND_COLORS: Record<TimelineDatum["band"], string> = {
  recent: "#f06e00",
  foundational: "#14274c",
  unknown: "#515c65",
};

const WIDTH = 640;
const HEIGHT = 260;
const PAD_LEFT = 48;
const PAD_RIGHT = 16;
const PAD_TOP = 16;
const PAD_BOTTOM = 32;

export default function CandidateTimeline({
  rows,
  onSelect,
}: {
  rows: TimelineDatum[];
  onSelect: (workId: number) => void;
}) {
  const placed = rows.filter((row) => row.year != null);
  const years = placed.map((row) => row.year as number);
  const minYear = Math.min(...years);
  const maxYear = Math.max(...years);
  const maxScore = Math.max(1, ...rows.map((row) => row.score));
  const span = Math.max(1, maxYear - minYear);
  const x = (year: number) => PAD_LEFT + ((year - minYear) / span) * (WIDTH - PAD_LEFT - PAD_RIGHT);
  const y = (score: number) =>
    HEIGHT - PAD_BOTTOM - (score / maxScore) * (HEIGHT - PAD_TOP - PAD_BOTTOM);

  return (
    <div className="space-y-1">
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        role="img"
        aria-label={`Timeline of ${placed.length} candidates: year left to right, link score bottom to top. ${rows.filter((r) => r.band === "recent").length} recent (orange), ${rows.filter((r) => r.band === "foundational").length} foundational (navy), ${rows.length - placed.length} without a year are not drawn. The table lists every candidate.`}
        className="w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)]"
      >
        {/* Axes */}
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
        <text x={PAD_LEFT} y={HEIGHT - 10} className="fill-current text-xs" textAnchor="start">
          {minYear}
        </text>
        <text
          x={WIDTH - PAD_RIGHT}
          y={HEIGHT - 10}
          className="fill-current text-xs"
          textAnchor="end"
        >
          {maxYear}
        </text>
        <text
          x={12}
          y={PAD_TOP + 4}
          className="fill-current text-xs"
          textAnchor="start"
          transform={`rotate(-90 12 ${PAD_TOP + 4})`}
        >
          Links
        </text>
        {placed.map((row) => (
          <circle
            key={row.work_id}
            cx={x(row.year as number)}
            cy={y(row.score)}
            r={4}
            fill={BAND_COLORS[row.band]}
            onClick={() => onSelect(row.work_id)}
            className="cursor-pointer"
          >
            <title>{`${row.title} (${row.year}): ${row.score.toFixed(1)} links`}</title>
          </circle>
        ))}
      </svg>
      <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--muted-foreground)]">
        <span>
          <span aria-hidden className="mr-1 inline-block size-2.5 rounded-full bg-[#14274c]" />
          Foundational
        </span>
        <span>
          <span aria-hidden className="mr-1 inline-block size-2.5 rounded-full bg-[#f06e00]" />
          Recent (last {RECENT_WINDOW_YEARS} years)
        </span>
        <span>Click a dot to open it. The table above lists every candidate.</span>
      </p>
    </div>
  );
}
