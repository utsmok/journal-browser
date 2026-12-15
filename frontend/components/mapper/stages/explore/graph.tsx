"use client";

/**
 * Sigma graph of the explorer network, loaded on demand (React.lazy in
 * index.tsx keeps sigma and graphology out of the initial bundle, and
 * the toggle means the module never renders during SSR). The layout is
 * one capped ForceAtlas2 pass on mount, no animation loop; a layout
 * stored per project warm-starts it (DESIGN.md 329-330). The candidate
 * table stays the accessible view of the same papers.
 */
import Graph from "graphology";
import forceAtlas2 from "graphology-layout-forceatlas2";
import * as React from "react";
import Sigma from "sigma";

import {
  GRAPH_LAYOUT_ITERATIONS,
  WARM_LAYOUT_ITERATIONS,
  loadGraphLayout,
  saveGraphLayout,
  type GraphPosition,
} from "@/lib/mapper/explorer-graph";

export type GraphDatum = {
  work_id: number;
  title: string;
  state: "core" | "included" | "candidate" | "excluded";
  linkCount: number;
};

// Theme colors (app/globals.css): core is the primary orange, included
// the secondary navy, candidates the muted gray.
const STATE_COLORS: Record<GraphDatum["state"], string> = {
  core: "#f06e00",
  included: "#14274c",
  candidate: "#515c65",
  excluded: "#dee2e6",
};

export default function CandidateGraph({
  projectId,
  nodes,
  edges,
  onSelect,
}: {
  projectId: string;
  nodes: GraphDatum[];
  edges: [number, number][];
  onSelect: (workId: number) => void;
}) {
  const containerRef = React.useRef<HTMLDivElement | null>(null);
  // Latest callback without rebuilding the graph on re-renders.
  const onSelectRef = React.useRef(onSelect);
  React.useEffect(() => {
    onSelectRef.current = onSelect;
  });

  React.useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const saved = loadGraphLayout(projectId);
    const graph = new Graph({ multi: false, type: "undirected" });
    const maxLinks = Math.max(
      1,
      ...nodes.filter((n) => n.state === "candidate").map((n) => n.linkCount),
    );
    let warm = false;
    nodes.forEach((node, index) => {
      const key = String(node.work_id);
      const angle = (index / Math.max(1, nodes.length)) * Math.PI * 2;
      const start = saved[key];
      if (start) warm = true;
      graph.addNode(key, {
        label: node.title,
        // Stored position when one exists, else the deterministic circle.
        x: start ? start.x : Math.cos(angle),
        y: start ? start.y : Math.sin(angle),
        // Selection papers are the anchors: fixed size; candidates grow
        // with their link count to the selection.
        size: node.state === "candidate" ? 4 + 8 * Math.sqrt(node.linkCount / maxLinks) : 9,
        color: STATE_COLORS[node.state],
      });
    });
    for (const [a, b] of edges) {
      const source = String(a);
      const target = String(b);
      if (graph.hasNode(source) && graph.hasNode(target) && !graph.hasEdge(source, target)) {
        graph.addEdge(source, target, { color: "#dee2e6", size: 1 });
      }
    }

    forceAtlas2.assign(graph, {
      iterations: warm ? WARM_LAYOUT_ITERATIONS : GRAPH_LAYOUT_ITERATIONS,
      settings: {
        ...forceAtlas2.inferSettings(graph),
        barnesHutOptimize: graph.order > 100,
        gravity: 1,
      },
    });
    // Persist for the next toggle or round: the re-layout warm-starts.
    const positions: Record<string, GraphPosition> = {};
    graph.forEachNode((node, attrs) => {
      positions[node] = { x: attrs.x, y: attrs.y };
    });
    saveGraphLayout(projectId, positions);

    const renderer = new Sigma(graph, container, {
      settings: { labelRenderedSizeThreshold: 8 },
    });
    renderer.on("clickNode", ({ node }) => onSelectRef.current(Number(node)));
    return () => {
      renderer.kill();
    };
  }, [nodes, edges, projectId]);

  return (
    <div className="space-y-1">
      <div
        ref={containerRef}
        role="img"
        aria-label="Citation network. Core papers are orange, included papers navy, candidates gray. The candidate table lists the same papers."
        className="h-[420px] w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)]"
      />
      <p className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-[var(--muted-foreground)]">
        <span>
          <span aria-hidden className="mr-1 inline-block size-2.5 rounded-full bg-[#f06e00]" />
          Core
        </span>
        <span>
          <span aria-hidden className="mr-1 inline-block size-2.5 rounded-full bg-[#14274c]" />
          Included
        </span>
        <span>
          <span aria-hidden className="mr-1 inline-block size-2.5 rounded-full bg-[#515c65]" />
          Candidate
        </span>
        <span>Larger dot, more links to your selection. Click a dot to open it.</span>
      </p>
    </div>
  );
}
