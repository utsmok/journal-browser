"use client";

import { useTranslations } from "next-intl";
import Link from "next/link";
import * as React from "react";

import { useInstitution } from "@/hooks/use-institution";
import { useSiteMeta } from "@/hooks/use-site-meta";
import type { NeighbourhoodMap as MapData, NeighbourNode } from "@/lib/api";

const VIEW_W = 720;
const VIEW_H = 460;
const LABEL_MAX = 28;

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

/** Labels that fit: biggest journals first, skipping any label whose box
 * would overlap one already placed or run under a node circle. Unlabelled
 * nodes keep their tooltip. */
function placedLabels(
  map: MapData,
  radius: (works: number) => number,
  labelOf: (node: NeighbourNode) => string,
): Set<string> {
  const boxes: [number, number, number, number][] = [];
  for (const node of [map.focus, ...map.nodes]) {
    const r = radius(node.works);
    boxes.push([node.x - r - 1, node.y - r - 1, node.x + r + 1, node.y + r + 1]);
  }
  const placed = new Set<string>();
  for (const node of [map.focus, ...[...map.nodes].sort((a, b) => b.works - a.works)]) {
    const w = labelOf(node).length * 7;
    const y = node.y + radius(node.works) + 12;
    const box: [number, number, number, number] = [node.x - w / 2, y - 10, node.x + w / 2, y + 2];
    if (boxes.some((b) => box[0] < b[2] && b[0] < box[2] && box[1] < b[3] && b[1] < box[3])) {
      continue;
    }
    boxes.push(box);
    placed.add(node.issn_l);
  }
  return placed;
}

/** VOSviewer-style neighbourhood network for one journal. The backend
 * precomputes the PCA layout; this draws it as plain SVG — no graph
 * library. Nodes are native SVG links, so keyboard and assistive tech
 * get them for free (Modern Web Guidance: prefer native elements, name
 * SVGs with aria-label). */
export function NeighbourhoodMapCard({ map }: { map: MapData }) {
  const t = useTranslations("journals");
  const inst = useInstitution();
  const site = useSiteMeta();
  const fields = React.useMemo(() => clusterFields(map), [map]);
  const colorOf = (field: string | null) =>
    field != null && fields.includes(field)
      ? CLUSTER_COLORS[fields.indexOf(field)]
      : "var(--org-other)";
  const maxWorks = Math.max(1, map.focus.works, ...map.nodes.map((n) => n.works));
  const radius = (works: number) => 4 + 9 * Math.sqrt(works / maxWorks);
  const edgeWidth = (weight: number) => 0.75 + 2.25 * Math.min(1, Math.max(0, weight));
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
  const labelled = placedLabels(map, radius, labelOf);

  return (
    <div className="space-y-2">
      <p className="text-xs text-[var(--muted-foreground)]">
        {t("map.note", { name: site.name, short: site.short })}
      </p>
      <svg
        viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
        role="img"
        aria-label={t("map.title")}
        className="w-full"
      >
        {map.edges.map((edge) => {
          const a =
            edge.a === map.focus.issn_l ? map.focus : map.nodes.find((n) => n.issn_l === edge.a);
          const b =
            edge.b === map.focus.issn_l ? map.focus : map.nodes.find((n) => n.issn_l === edge.b);
          if (!a || !b) return null;
          return (
            <line
              key={`${edge.a}-${edge.b}-${edge.kind}`}
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              stroke="var(--muted-foreground)"
              strokeOpacity={edge.kind === "cocitation" ? 0.5 : 0.35}
              strokeWidth={edgeWidth(edge.weight)}
              strokeDasharray={edge.kind === "cocitation" ? "5 4" : undefined}
            />
          );
        })}
        <Link
          href={`/${inst}/journals/${map.focus.issn_l}`}
          aria-label={t("map.focusAria", { title: labelOf(map.focus) })}
        >
          <circle
            cx={map.focus.x}
            cy={map.focus.y}
            r={radius(map.focus.works)}
            fill="var(--primary)"
            stroke="var(--background)"
            strokeWidth={1.5}
          >
            <title>{t("map.focusAria", { title: map.focus.title ?? map.focus.issn_l })}</title>
          </circle>
          <text
            x={map.focus.x}
            y={map.focus.y + radius(map.focus.works) + 12}
            textAnchor="middle"
            fontSize={11}
            className="hidden font-medium sm:inline"
            fill="var(--foreground)"
          >
            {labelOf(map.focus)}
          </text>
        </Link>
        {map.nodes.map((node) => (
          <Link
            key={node.issn_l}
            href={`/${inst}/journals/${node.issn_l}`}
            aria-label={t("map.nodeAria", {
              title: node.title ?? node.issn_l,
              detail: detailOf(node),
            })}
          >
            <circle
              cx={node.x}
              cy={node.y}
              r={radius(node.works)}
              fill={colorOf(node.field ?? null)}
              fillOpacity={0.85}
            >
              <title>{detailOf(node)}</title>
            </circle>
            {labelled.has(node.issn_l) && (
              <text
                x={node.x}
                y={node.y + radius(node.works) + 12}
                textAnchor="middle"
                fontSize={11}
                className="hidden sm:inline"
                fill="var(--muted-foreground)"
              >
                {labelOf(node)}
              </text>
            )}
          </Link>
        ))}
      </svg>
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
              strokeOpacity={0.35}
              strokeWidth={2}
            />
          </svg>
          {t("map.edgeTopic")}
        </span>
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
              strokeDasharray="5 4"
            />
          </svg>
          {t("map.edgeCocitation")}
        </span>
      </div>
    </div>
  );
}
