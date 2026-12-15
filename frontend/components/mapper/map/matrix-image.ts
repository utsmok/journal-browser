import { verdictLabel } from "./attention";
import { abstractionColor } from "./colors";
import type { Cell, Method, Target } from "./types";

/** A plain SVG snapshot of the gap matrix (row per approach, column per
 * target), for the client-side PNG/SVG export. Built as a string so it can
 * be rasterized to PNG or saved as SVG without a DOM walker. */

const CELL_W = 92;
const CELL_H = 34;
const LABEL_W = 220;
const GROUP_H = 26;
const PAD = 12;
const TOTAL_H = 30;

function esc(s: string): string {
  return s
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

export function buildMatrixSvg(
  methods: Method[],
  targets: Target[],
  cells: Cell[],
  dismissed: Set<string>,
): string {
  const byPair = new Map(cells.map((c) => [c.key, c] as const));
  const grouped = new Map<string, Method[]>();
  for (const m of methods) {
    const list = grouped.get(m.abstraction) ?? [];
    list.push(m);
    grouped.set(m.abstraction, list);
  }
  const groups = [...grouped.entries()];
  const width = PAD * 2 + LABEL_W + targets.length * CELL_W;
  const height = PAD * 2 + TOTAL_H + groups.length * (GROUP_H + 1) + methods.length * CELL_H;
  const parts: string[] = [
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" font-family="sans-serif">`,
    `<rect width="${width}" height="${height}" fill="#ffffff"/>`,
  ];
  const headerY = PAD + 20;
  targets.forEach((t, i) => {
    const x = PAD + LABEL_W + i * CELL_W;
    parts.push(
      `<text x="${x + CELL_W / 2}" y="${headerY}" font-size="11" text-anchor="middle" fill="#334155">${esc(t.label)}</text>`,
    );
  });
  let y = PAD + TOTAL_H;
  for (const [abstraction, group] of groups) {
    parts.push(
      `<rect x="${PAD}" y="${y}" width="${LABEL_W + targets.length * CELL_W}" height="${GROUP_H}" fill="#f1f5f9"/>`,
      `<circle cx="${PAD + 12}" cy="${y + GROUP_H / 2}" r="5" fill="${abstractionColor(abstraction)}"/>`,
      `<text x="${PAD + 24}" y="${y + GROUP_H / 2 + 4}" font-size="11" font-weight="600" fill="#334155">${esc(abstraction)}</text>`,
    );
    y += GROUP_H;
    for (const m of group) {
      y += CELL_H;
      parts.push(
        `<text x="${PAD + 10}" y="${y - 12}" font-size="11" fill="#0f172a">${esc(m.label)}</text>`,
        `<line x1="${PAD}" y1="${y}" x2="${width - PAD}" y2="${y}" stroke="#e2e8f0"/>`,
      );
      targets.forEach((t, i) => {
        const cell = byPair.get(`${m.id}|${t.id}`);
        const cx = PAD + LABEL_W + i * CELL_W;
        const label = cell ? verdictLabel(cell, dismissed.has(cell.key)) : "";
        if (!cell) return;
        const emphasized = label === "deficit" || label === "gap and deficit";
        parts.push(
          `<text x="${cx + CELL_W / 2}" y="${y - 12}" font-size="11" text-anchor="middle" fill="${emphasized ? "#0f172a" : "#64748b"}" font-weight="${emphasized ? 700 : 400}">${cell.total}</text>`,
        );
        if (cell.gap && !dismissed.has(cell.key)) {
          const r = 11;
          parts.push(
            `<circle cx="${cx + CELL_W / 2}" cy="${y - 16}" r="${r}" fill="none" stroke="#94a3b8" stroke-dasharray="3 3"/>`,
          );
        }
        if (label) {
          parts.push(
            `<text x="${cx + CELL_W / 2}" y="${y - 2}" font-size="9" text-anchor="middle" fill="#64748b">${esc(label)}</text>`,
          );
        }
      });
    }
  }
  parts.push("</svg>");
  return parts.join("\n");
}
