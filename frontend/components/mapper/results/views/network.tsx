"use client";

/**
 * Network view (PUREsuggest / Connected Papers): the top visible rows
 * plus every seed and kept paper, placed by their citation links and
 * coloured by topic group. Sigma loads only when this view opens, the
 * way the old explorer graph did.
 */
import { useTranslations } from "next-intl";
import * as React from "react";

import { Button } from "@/components/ui/button";
import {
  hoverTitle,
  NO_CLUSTER_COLOR,
  pickNetworkNodes,
  restrictEdges,
  STATE_COLORS,
} from "@/lib/mapper/results-graph";
import { useResultsView, type ResultRow } from "@/lib/mapper/results";

const NetworkGraph = React.lazy(() => import("./network-sigma"));

export default function NetworkView() {
  const { visible, data, checked, focus } = useResultsView();
  const t = useTranslations("mapperViews");
  const [byYear, setByYear] = React.useState(false);

  // The node set signature keeps sigma and the layout stable while
  // unrelated state (sort, checks, focus) changes.
  const { sig, edgeSig, rows, edges } = React.useMemo(() => {
    const all = data?.results ?? [];
    const ids = pickNetworkNodes(visible, all);
    const picked = new Map<number, ResultRow>();
    for (const row of visible) {
      if (ids.has(row.work_id)) picked.set(row.work_id, row);
    }
    for (const row of all) {
      if ((row.state === "core" || row.state === "included") && !picked.has(row.work_id)) {
        picked.set(row.work_id, row);
      }
    }
    const kept = restrictEdges(data?.edges ?? [], ids);
    return {
      sig: [...ids].sort((a, b) => a - b).join(","),
      edgeSig: kept.map(([a, b]) => `${a}:${b}`).join(","),
      rows: [...picked.values()],
      edges: kept,
    };
  }, [visible, data]);

  const hoverText = React.useCallback(
    (row: Pick<ResultRow, "title" | "year" | "score">) => {
      const score = row.score.toFixed(2);
      return row.year === null
        ? t("hover.noYear", { title: hoverTitle(row), score })
        : t("hover.title", { title: hoverTitle(row), year: row.year, score });
    },
    [t],
  );

  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Button
          variant={byYear ? "default" : "outline"}
          size="sm"
          aria-pressed={byYear}
          onClick={() => setByYear((value) => !value)}
        >
          {t("network.byYear")}
        </Button>
      </div>
      {rows.length === 0 ? (
        <p className="py-8 text-center text-sm text-[var(--muted-foreground)]">{t("empty")}</p>
      ) : (
        <React.Suspense
          fallback={
            <div className="flex h-[480px] items-center justify-center rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] text-sm text-[var(--muted-foreground)]">
              {t("loading")}
            </div>
          }
        >
          <NetworkGraph
            sig={sig}
            edgeSig={edgeSig}
            rows={rows}
            edges={edges}
            checked={checked}
            byYear={byYear}
            focus={focus}
            hoverText={hoverText}
            ariaLabel={t("network.aria", { count: rows.length })}
          />
        </React.Suspense>
      )}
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
        <span>{t("network.legendSize")}</span>
        <span>{t("network.legendChecked")}</span>
      </p>
    </div>
  );
}
