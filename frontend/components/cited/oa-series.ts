import type { LineSeries } from "@/components/charts/line-chart";
import {
  citedOaColor,
  CITED_OA_GROUPS,
  needGroups,
  READ_SPLIT_COLORS,
  type CitedOaGroup,
  type ReadSplitKey,
} from "@/components/cited/shared";
import type { CitedOaTrendPoint } from "@/lib/api";

/** How the stacked open-access layers are scaled: `share` divides by the
 * known references of the year (the layers sum to 100%), `count` plots
 * raw reference counts and adds the unknown-status layer. */
export type OaStackMode = "share" | "count";

export type OaStackOptions = {
  /** Display names of the OA groups (`useCitedOaLabels()`). */
  labels: Record<CitedOaGroup, string>;
  /** Display names of the read split (`useCitedReadLabels()`). */
  readLabels: Record<ReadSplitKey, string>;
  /** The need switch: groups counted as needing access ride the two read
   * parts instead of their own layers. */
  need: string[] | undefined;
  mode?: OaStackMode;
  /** Label of the unknown-status layer (count mode only). */
  unknownLabel?: string;
};

/** The stacked layers of the per-year open-access chart: one area per
 * open OA group (the groups outside the need switch, unknown left out in
 * share mode), then the two needs-access parts in read-split colours.
 * Shares are null for a year without known references. Layers without a
 * single positive point stay out. */
export function oaStackSeries(
  points: CitedOaTrendPoint[],
  { labels, readLabels, need, mode = "share", unknownLabel }: OaStackOptions,
): LineSeries[] {
  const share = mode === "share";
  const y = (part: number, p: CitedOaTrendPoint): number | null =>
    share ? (p.known ? part / p.known : null) : part;
  const lines: LineSeries[] = [
    ...CITED_OA_GROUPS.filter(
      (group) => group !== "unknown" && !needGroups(need).includes(group),
    ).map((group: CitedOaGroup) => ({
      id: group,
      label: labels[group],
      color: citedOaColor(group),
      points: points.map((p) => ({ x: p.year, y: y(p.oa[group], p) })),
    })),
    ...(share
      ? []
      : [
          {
            id: "unknown",
            label: unknownLabel ?? labels.unknown,
            color: citedOaColor("unknown"),
            points: points.map((p) => ({ x: p.year, y: p.oa.unknown })),
          },
        ]),
    {
      id: "needs_read",
      label: readLabels.covered,
      color: READ_SPLIT_COLORS.covered,
      points: points.map((p) => ({ x: p.year, y: y(p.needs_read, p) })),
    },
    {
      id: "needs_uncovered",
      label: readLabels.uncovered,
      color: READ_SPLIT_COLORS.uncovered,
      points: points.map((p) => ({ x: p.year, y: y(p.needs_uncovered, p) })),
    },
  ];
  return lines.filter((line) => line.points.some((p) => p.y != null && p.y > 0));
}
