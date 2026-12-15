"use client";

import { Cite } from "@citation-js/core";
// Self-registers the RIS input/output formats on import; the module
// augmentation also types Cite.format("ris").
import "@citation-js/plugin-ris";

import type { Paper } from "./types";

/** RFC 4180 field: quote everything, double embedded quotes. */
function csvField(f: unknown): string {
  return `"${String(f ?? "").replaceAll('"', '""')}"`;
}

/** Save a string with an explicit MIME type. */
export function downloadText(name: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

export function saveCsv(name: string, rows: string[]) {
  // BOM so Excel reads accents and µ in titles correctly.
  downloadText(name, `\ufeff${rows.join("\r\n")}`, "text/csv;charset=utf-8");
}

export function csvRows(header: string[], rows: unknown[][]): string {
  return [header, ...rows].map((fields) => fields.map(csvField).join(",")).join("\r\n");
}

export function toBibtex(papers: Paper[]): string {
  const clean = (s: string) => s.replace(/[{}]/g, "");
  return papers
    .map((p) => {
      const key = p.id;
      const fields = [
        `  title = {${clean(p.title)}}`,
        `  author = {${clean(p.authors)}}`,
        p.year ? `  year = {${p.year}}` : null,
        p.venue ? `  journal = {${clean(p.venue)}}` : null,
        p.doi ? `  doi = {${clean(p.doi)}}` : null,
        `  url = {${p.doi ? `https://doi.org/${p.doi}` : `https://openalex.org/${p.id}`}}`,
      ].filter(Boolean);
      return `@article{${key},\n${fields.join(",\n")}\n}`;
    })
    .join("\n\n");
}

export function downloadBibtex(papers: Paper[], filename: string) {
  downloadText(filename, toBibtex(papers), "application/x-bibtex;charset=utf-8");
}

/** One paper as a CSL entry for citation-js. The map stores display-name
 * author strings ("J. Smith, A. Jones et al."), so authors go in as
 * literals; the BibTeX export carries the same limitation. */
function toCslEntry(p: Paper) {
  return {
    id: p.id,
    type: "article-journal",
    title: p.title,
    author: p.authors
      ? p.authors
          .split(", ")
          .map((name) => name.replace(/ et al\.$/, ""))
          .filter(Boolean)
          .map((name) => ({ literal: name }))
      : [],
    issued: p.year ? { "date-parts": [[p.year]] } : undefined,
    "container-title": p.venue ?? undefined,
    DOI: p.doi ?? undefined,
    URL: p.doi ? `https://doi.org/${p.doi}` : `https://openalex.org/${p.id}`,
  };
}

/** RIS through citation-js and its RIS plugin. */
export async function toRis(papers: Paper[]): Promise<string> {
  if (papers.length === 0) return "";
  return new Cite(papers.map(toCslEntry)).format("ris");
}

export async function downloadRis(papers: Paper[], filename: string) {
  downloadText(filename, await toRis(papers), "application/x-research-info-systems;charset=utf-8");
}

/** Serialize an SVG element with explicit solid color and font attributes so
 * it renders cleanly when dropped into PowerPoint or Illustrator. */
export function downloadSvg(svgEl: SVGSVGElement | null, filename: string) {
  if (!svgEl) return;
  const clone = svgEl.cloneNode(true) as SVGSVGElement;
  const style = getComputedStyle(svgEl);
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  clone.style.color = style.color;
  clone.style.backgroundColor = getComputedStyle(document.body).backgroundColor || "#ffffff";
  clone.style.fontFamily = style.fontFamily || "sans-serif";
  const serializer = new XMLSerializer();
  const source = `<?xml version="1.0" encoding="UTF-8"?>\n${serializer.serializeToString(clone)}`;
  downloadText(filename, source, "image/svg+xml;charset=utf-8");
}

/** Rasterize an SVG string to a PNG download (the matrix snapshot). */
export async function downloadSvgAsPng(svg: string, filename: string, scale = 2) {
  const blob = new Blob([svg], { type: "image/svg+xml;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  try {
    const image = new Image();
    const loaded = Promise.withResolvers<void>();
    image.onload = () => loaded.resolve();
    image.onerror = () => loaded.reject(new Error("the snapshot could not be rendered"));
    image.src = url;
    await loaded.promise;
    const canvas = document.createElement("canvas");
    canvas.width = image.naturalWidth * scale;
    canvas.height = image.naturalHeight * scale;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("canvas unavailable");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    const pngUrl = canvas.toDataURL("image/png");
    const a = document.createElement("a");
    a.href = pngUrl;
    a.download = filename;
    a.click();
  } finally {
    URL.revokeObjectURL(url);
  }
}
