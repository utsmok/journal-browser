"use client";

import { useTranslations } from "next-intl";
import Link from "next/link";
import * as React from "react";

import { useInstitution } from "@/hooks/use-institution";
import { useSiteMeta } from "@/hooks/use-site-meta";
import type { NeighbourhoodMap as MapData, NeighbourNode } from "@/lib/api";

const VIEW_W = 720;
const VIEW_H = 460;
const CX = VIEW_W / 2;
const LABEL_MAX = 30;
/** Approximate glyph width at the 11-unit label size, for collision boxes. */
const CHAR_W = 6.2;

/** The org-type spectrum from globals.css: the existing categorical
 * palette, assigned to field clusters by rank. Fields beyond the palette
 * share --org-other. */
const CLUSTER_COLORS = [
  "var(--org-education)",
  "var(--org-facility)",
  "var(--org-healthcare)",
  "var(--org-company)",
  "var(--org-government)",
  "var(--org-nonprofit)",
  "var(--org-funder)",
  "var(--org-archive)",
];

function clusterFields(map: MapData): string[] {
  const counts = new Map<string, number>();
  for (const node of map.nodes) {
    if (node.field) counts.set(node.field, (counts.get(node.field) ?? 0) + 1);
  }
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([field]) => field)
    .slice(0, CLUSTER_COLORS.length);
}

/** Where a label goes: beside its circle, on the side facing away from
 * the centre, so labels fan outward instead of stacking on the links. */
function labelPos(node: NeighbourNode, r: number, flip = false) {
  const side = (node.x >= CX ? 1 : -1) * (flip ? -1 : 1);
  return {
    x: node.x + side * (r + 4),
    y: node.y + 4,
    anchor: side > 0 ? ("start" as const) : ("end" as const),
  };
}

/** Labels that fit: biggest journals first, skipping any label whose box
 * would overlap one already placed, run under a circle, or clip the
 * viewport. Unlabelled nodes keep their tooltip and show on hover. */
function placedLabels(
  map: MapData,
  radius: (works: number) => number,
  labelOf: (node: NeighbourNode) => string,
): Set<string> {
  const rf = radius(map.focus.works) + 2;
  const boxes: [number, number, number, number][] = [];
  for (const node of [map.focus, ...map.nodes]) {
    const r = radius(node.works);
    boxes.push([node.x - r - 1, node.y - r - 1, node.x + r + 1, node.y + r + 1]);
  }
  const focusW = labelOf(map.focus).length * 6.8;
  const focusY = map.focus.y + rf + 18;
  boxes.push([map.focus.x - focusW / 2 - 2, focusY - 11, map.focus.x + focusW / 2 + 2, focusY + 4]);
  const placed = new Set<string>();
  for (const node of [...map.nodes].sort((a, b) => b.works - a.works)) {
    const w = labelOf(node).length * CHAR_W;
    const pos = labelPos(node, radius(node.works));
    const x0 = pos.anchor === "start" ? pos.x : pos.x - w;
    const box: [number, number, number, number] = [x0, pos.y - 9, x0 + w, pos.y + 3];
    if (
      box[0] < 0 ||
      box[2] > VIEW_W ||
      box[1] < 0 ||
      box[3] > VIEW_H ||
      boxes.some((b) => box[0] < b[2] && b[0] < box[2] && box[1] < b[3] && b[1] < box[3])
    ) {
      continue;
    }
    boxes.push(box);
    placed.add(node.issn_l);
  }
  return placed;
}

/** VOSviewer-style neighbourhood network for one journal. The backend
 * precomputes a radial layout (the focus in the centre, closer means more
 * alike); this draws it as plain SVG, no graph library. Nodes are native
 * SVG links, so keyboard and assistive tech get them for free. Pointing at
 * or focusing a node highlights its links and names its neighbours. */
export function NeighbourhoodMapCard({ map }: { map: MapData }) {
  const t = useTranslations("journals");
  const inst = useInstitution();
  const site = useSiteMeta();
  const [active, setActive] = React.useState<string | null>(null);
  const fields = React.useMemo(() => clusterFields(map), [map]);
  const colorOf = (field: string | null) =>
    field != null && fields.includes(field)
      ? CLUSTER_COLORS[fields.indexOf(field)]
      : "var(--org-other)";
  const maxWorks = Math.max(1, map.focus.works, ...map.nodes.map((n) => n.works));
  const radius = (works: number) => 4 + 9 * Math.sqrt(works / maxWorks);
  const edgeWidth = (weight: number) => 0.5 + 1.75 * Math.min(1, Math.max(0, weight));
  const labelOf = (node: NeighbourNode) => {
    const title = node.title ?? node.issn_l;
    return title.length > LABEL_MAX ? `${title.slice(0, LABEL_MAX - 1)}…` : title;
  };
  const detailOf = (node: NeighbourNode) => {
    const parts: string[] = [];
    if (node.similarity != null) {
      parts.push(t("map.topicMatch", { percent: Math.round(node.similarity * 100) }));
    } else if (node.shared_topics > 0) {
      parts.push(t("map.sharedTopics", { count: node.shared_topics }));
    }
    if (node.co_citing_works != null) {
      parts.push(t("map.cocitation", { count: node.co_citing_works }));
    }
    return parts.join("; ");
  };
  const focusId = map.focus.issn_l;
  const byId = new Map([map.focus, ...map.nodes].map((n) => [n.issn_l, n]));
  const hasCocitation = map.edges.some((e) => e.kind === "cocitation");
  const activeNode = active ? byId.get(active) : undefined;
  const linked = new Set<string>();
  if (active) {
    linked.add(active);
    for (const e of map.edges) {
      if (e.a === active) linked.add(e.b);
      if (e.b === active) linked.add(e.a);
    }
  }
  const labelled = active
    ? new Set([...linked].filter((id) => id !== focusId))
    : placedLabels(map, radius, labelOf);
  const hoverProps = (id: string) => ({
    onMouseEnter: () => setActive(id),
    onMouseLeave: () => setActive(null),
    onFocus: () => setActive(id),
    onBlur: () => setActive(null),
  });
  const fade = "motion-safe:transition-opacity motion-safe:duration-150";
  // A halo in the card colour keeps labels readable where links cross them.
  const halo = { stroke: "var(--card)", strokeWidth: 3, paintOrder: "stroke" } as const;

  return (
    <div className="space-y-2">
      <p className="text-xs text-[var(--muted-foreground)]">
        {t("map.note", { name: site.name, short: site.short })}
      </p>
      <svg
        viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
        role="group"
        aria-label={t("map.title")}
        className="mx-auto w-full max-w-4xl"
      >
        {map.edges.map((edge) => {
          const a = byId.get(edge.a);
          const b = byId.get(edge.b);
          if (!a || !b) return null;
          const touches = active != null && (edge.a === active || edge.b === active);
          const spoke = edge.kind === "topic" && (edge.a === focusId || edge.b === focusId);
          if (spoke && !touches && hasCocitation) return null;
          const cocitation = edge.kind === "cocitation";
          const rest = cocitation ? 0.6 : spoke ? 0.15 : 0.3;
          return (
            <line
              key={`${edge.a}-${edge.b}-${edge.kind}`}
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              className={fade}
              stroke={cocitation ? "var(--foreground)" : "var(--muted-foreground)"}
              strokeOpacity={active == null ? rest : touches ? 0.9 : 0.05}
              strokeWidth={edgeWidth(edge.weight)}
              strokeDasharray={cocitation ? "4 3" : undefined}
            />
          );
        })}
        {map.nodes.map((node) => {
          const r = radius(node.works);
          const rawPos = labelPos(node, r);
          const label = labelOf(node);
          const labelW = label.length * CHAR_W;
          const x0 = rawPos.anchor === "start" ? rawPos.x : rawPos.x - labelW;
          const clips = x0 < 2 || x0 + labelW > VIEW_W - 2;
          const pos = node.issn_l === active && clips ? labelPos(node, r, true) : rawPos;
          const dimmed = active != null && !linked.has(node.issn_l);
          const detail = detailOf(node);
          const nodeTitle = detail
            ? `${node.title ?? node.issn_l}: ${detail}`
            : (node.title ?? node.issn_l);
          return (
            <Link
              key={node.issn_l}
              href={`/${inst}/journals/${node.issn_l}`}
              aria-label={t("map.nodeAria", {
                title: node.title ?? node.issn_l,
                detail,
              })}
              className={`${fade} focus:outline-none [&:focus-visible_circle]:stroke-[var(--ring)] [&:focus-visible_circle]:stroke-[3]`}
              style={{ opacity: dimmed ? 0.2 : 1 }}
              {...hoverProps(node.issn_l)}
            >
              <circle
                cx={node.x}
                cy={node.y}
                r={r}
                fill={colorOf(node.field ?? null)}
                stroke="var(--card)"
                strokeWidth={1.5}
              >
                <title>{nodeTitle}</title>
              </circle>
              {labelled.has(node.issn_l) && (
                <text
                  x={pos.x}
                  y={pos.y}
                  textAnchor={pos.anchor}
                  fontSize={11}
                  className="hidden sm:inline"
                  fill={node.issn_l === active ? "var(--foreground)" : "var(--muted-foreground)"}
                  fontWeight={node.issn_l === active ? 600 : undefined}
                  {...halo}
                >
                  {label}
                </text>
              )}
            </Link>
          );
        })}
        <g
          tabIndex={0}
          aria-label={t("map.focusAria", { title: labelOf(map.focus) })}
          className="cursor-default focus:outline-none [&:focus-visible_circle]:stroke-[var(--ring)]"
          {...hoverProps(focusId)}
        >
          <circle
            cx={map.focus.x}
            cy={map.focus.y}
            r={radius(map.focus.works) + 2}
            fill="var(--foreground)"
            stroke="var(--primary)"
            strokeWidth={3}
          >
            <title>{t("map.focusAria", { title: map.focus.title ?? map.focus.issn_l })}</title>
          </circle>
          <text
            x={map.focus.x}
            y={map.focus.y + radius(map.focus.works) + 18}
            textAnchor="middle"
            fontSize={12}
            fontWeight={600}
            fill="var(--foreground)"
            {...halo}
          >
            {labelOf(map.focus)}
          </text>
        </g>
      </svg>
      <p className="min-h-5 text-xs text-[var(--muted-foreground)] sm:hidden">
        {activeNode
          ? `${activeNode.title ?? activeNode.issn_l}${detailOf(activeNode) ? `: ${detailOf(activeNode)}` : ""}`
          : labelOf(map.focus)}
      </p>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--muted-foreground)]">
        {fields.map((field) => (
          <span key={field} className="inline-flex items-center gap-1.5">
            <span
              aria-hidden
              className="inline-block size-2.5 rounded-full"
              style={{ backgroundColor: colorOf(field) }}
            />
            {field}
          </span>
        ))}
        <span className="inline-flex items-center gap-1.5">
          <svg aria-hidden width={26} height={8}>
            <line
              x1={0}
              y1={4}
              x2={26}
              y2={4}
              stroke="var(--muted-foreground)"
              strokeOpacity={0.5}
              strokeWidth={2}
            />
          </svg>
          {t("map.edgeTopic")}
        </span>
        {hasCocitation && (
          <span className="inline-flex items-center gap-1.5">
            <svg aria-hidden width={26} height={8}>
              <line
                x1={0}
                y1={4}
                x2={26}
                y2={4}
                stroke="var(--foreground)"
                strokeOpacity={0.7}
                strokeWidth={2}
                strokeDasharray="4 3"
              />
            </svg>
            {t("map.edgeCocitation")}
          </span>
        )}
      </div>
    </div>
  );
}
