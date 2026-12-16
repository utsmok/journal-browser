"use client";

/**
 * Sigma rendering for the network view, loaded on demand (React.lazy in
 * network.tsx keeps sigma and graphology out of the first bundle).
 * ForceAtlas2 runs once per node set; a module-level cache keyed by the
 * node-set signature keeps the layout stable across state changes that
 * keep the same papers.
 */
import Graph from "graphology";
import forceAtlas2 from "graphology-layout-forceatlas2";
import * as React from "react";
import Sigma from "sigma";

import {
  clusterColor,
  networkLabel,
  NETWORK_LABEL_COUNT,
  STATE_COLORS,
  type NetworkRow,
} from "@/lib/mapper/results-graph";
import type { ResultRow } from "@/lib/mapper/results";

type NetworkGraphProps = {
  /** Sorted node ids of the drawn set; the layout cache is keyed by it. */
  sig: string;
  edgeSig: string;
  rows: ResultRow[];
  edges: [number, number][];
  checked: Set<number>;
  byYear: boolean;
  focus: (workId: number | null) => void;
  hoverText: (row: Pick<NetworkRow, "title" | "year" | "score">) => string;
  ariaLabel: string;
};

/** Layouts kept per node set; a handful covers a session. */
const layoutCache = new Map<string, Record<string, { x: number; y: number }>>();
const LAYOUT_CACHE_MAX = 8;

/** ForceAtlas2 iterations per cold layout; synchronous at this node
 * count, like the old explorer graph. */
const LAYOUT_ITERATIONS = 80;

export default function NetworkGraph({
  sig,
  edgeSig,
  rows,
  edges,
  checked,
  byYear,
  focus,
  hoverText,
  ariaLabel,
}: NetworkGraphProps) {
  const containerRef = React.useRef<HTMLDivElement | null>(null);
  const rendererRef = React.useRef<Sigma | null>(null);
  // Latest rows, edges and callbacks without rebuilding the graph on
  // re-renders. Declared before the graph effect so a signature change
  // reads fresh values in the same commit.
  const live = React.useRef({ rows, edges, focus, hoverText });
  React.useEffect(() => {
    live.current = { rows, edges, focus, hoverText };
  });

  React.useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const { rows: drawRows, edges: drawEdges, hoverText: hover } = live.current;

    const graph = new Graph({ multi: false, type: "undirected" });
    const maxScore = Math.max(1, ...drawRows.map((row) => row.score));
    const labelled = new Set(
      [...drawRows]
        .sort((a, b) => b.score - a.score || a.rank - b.rank)
        .slice(0, NETWORK_LABEL_COUNT)
        .map((row) => row.work_id),
    );
    drawRows.forEach((row, index) => {
      const angle = (index / Math.max(1, drawRows.length)) * Math.PI * 2;
      const selection = row.state === "core" || row.state === "included";
      graph.addNode(String(row.work_id), {
        x: Math.cos(angle),
        y: Math.sin(angle),
        // 2-6 px by score, seeds and kept a little larger.
        size: (2 + 4 * Math.sqrt(Math.max(0, row.score) / maxScore)) * (selection ? 1.5 : 1),
        color:
          row.state === "core" || row.state === "included"
            ? STATE_COLORS[row.state]
            : clusterColor(row.cluster),
        label: labelled.has(row.work_id) ? networkLabel(row) : "",
        // Read back by the node reducer (hover) and the year layout.
        hover: hover(row),
        year: row.year,
        fx: 0,
      });
    });
    for (const [a, b] of drawEdges) {
      const source = String(a);
      const target = String(b);
      if (graph.hasNode(source) && graph.hasNode(target) && !graph.hasEdge(source, target)) {
        graph.addEdge(source, target, { color: "#e8ecf0", size: 0.5 });
      }
    }

    let positions = layoutCache.get(sig);
    if (!positions) {
      // LinLog attraction separates the topic groups instead of pulling
      // everything into one blob.
      forceAtlas2.assign(graph, {
        iterations: LAYOUT_ITERATIONS,
        settings: {
          ...forceAtlas2.inferSettings(graph),
          linLogMode: true,
          outboundAttractionDistribution: true,
          scalingRatio: 10,
          barnesHutOptimize: graph.order > 100,
          gravity: 1,
        },
      });
      const measured: Record<string, { x: number; y: number }> = {};
      graph.forEachNode((node, attrs) => {
        measured[node] = { x: attrs.x, y: attrs.y };
      });
      if (layoutCache.size >= LAYOUT_CACHE_MAX) layoutCache.clear();
      layoutCache.set(sig, measured);
      positions = measured;
    }
    graph.forEachNode((node) => {
      const pos = positions[node];
      graph.setNodeAttribute(node, "y", pos.y);
      graph.setNodeAttribute(node, "fx", pos.x);
    });

    // The year layout swaps each node's x; the ForceAtlas2 x stays in fx.
    const applyX = (byYearMode: boolean) => {
      graph.forEachNode((node, attrs) => {
        graph.setNodeAttribute(
          node,
          "x",
          byYearMode && typeof attrs.year === "number" ? attrs.year : attrs.fx,
        );
      });
    };
    applyX(byYear);

    const renderer = new Sigma(graph, container, {
      settings: { labelRenderedSizeThreshold: 0 },
      nodeReducer: (key, _data, attrs, state) => {
        if (state.isHovered) return { label: attrs.hover as string };
        if (state.isHighlighted) return { labelVisibility: "visible" };
        return {};
      },
    });
    rendererRef.current = renderer;
    renderer.on("clickNode", ({ node }) => live.current.focus(Number(node)));
    renderer.on("clickStage", () => live.current.focus(null));

    return () => {
      renderer.kill();
      rendererRef.current = null;
    };
    // Rows and edges for a signature are rebuilt together; the layout
    // only depends on the node set.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sig, edgeSig]);

  // Checked papers show their label until unchecked (state drives the
  // node reducer).
  React.useEffect(() => {
    const renderer = rendererRef.current;
    if (!renderer) return;
    renderer.getGraph().forEachNode((key) => {
      renderer.setNodeState(key, { isHighlighted: checked.has(Number(key)) });
    });
  }, [checked]);

  React.useEffect(() => {
    const renderer = rendererRef.current;
    if (!renderer) return;
    const graph = renderer.getGraph();
    graph.forEachNode((node, attrs) => {
      graph.setNodeAttribute(
        node,
        "x",
        byYear && typeof attrs.year === "number" ? attrs.year : attrs.fx,
      );
    });
  }, [byYear]);

  return (
    <div
      ref={containerRef}
      role="img"
      aria-label={ariaLabel}
      className="h-[480px] w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)]"
    />
  );
}
