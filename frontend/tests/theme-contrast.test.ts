import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { citedOaColor } from "@/components/cited/shared";
import { ACCESS_TEXT } from "@/components/data-icons";
import { OA_TYPE_BARS } from "@/components/oa-composition";
import { buttonVariants } from "@/components/ui/button";

const GLOBALS_CSS_PATH = path.resolve(import.meta.dirname, "../app/globals.css");
const GLOBALS_CSS = fs.readFileSync(GLOBALS_CSS_PATH, "utf8");

/** Extract CSS custom property declarations from a top-level selector block. */
function parseTokenBlock(css: string, selector: ":root" | ".dark"): Record<string, string> {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = css.match(new RegExp(`^${escaped}\\s*\\{([\\s\\S]*?)\\n\\}`, "m"));
  if (!match) {
    throw new Error(`Could not find top-level ${selector} block in globals.css`);
  }
  const tokens: Record<string, string> = {};
  const declRe = /(--[a-z0-9-]+)\s*:\s*([^;]+);/gi;
  for (const decl of match[1].matchAll(declRe)) {
    tokens[decl[1]] = decl[2].trim();
  }
  return tokens;
}

/** Resolve var(--other) references within a theme token map (falling back to :root). */
function resolveColor(
  token: string,
  theme: Record<string, string>,
  fallback: Record<string, string>,
  seen = new Set<string>(),
): string {
  if (seen.has(token)) {
    throw new Error(`Circular CSS variable reference for ${token}`);
  }
  seen.add(token);
  const raw = theme[token] ?? fallback[token];
  if (!raw) {
    throw new Error(`Missing CSS token ${token}`);
  }
  const varMatch = raw.match(/^var\((--[a-z0-9-]+)\)$/i);
  if (varMatch) {
    return resolveColor(varMatch[1], theme, fallback, seen);
  }
  if (!/^#[0-9a-f]{6}$/i.test(raw)) {
    throw new Error(`Token ${token} resolved to non-hex value "${raw}"`);
  }
  return raw.toLowerCase();
}

function relativeLuminance(hex: string): number {
  const r = Number.parseInt(hex.slice(1, 3), 16) / 255;
  const g = Number.parseInt(hex.slice(3, 5), 16) / 255;
  const b = Number.parseInt(hex.slice(5, 7), 16) / 255;
  const linearize = (c: number) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return 0.2126 * linearize(r) + 0.7152 * linearize(g) + 0.0722 * linearize(b);
}

/** WCAG 2.2 contrast ratio between two 6-digit hex colors. */
function contrastRatio(hexA: string, hexB: string): number {
  const lumA = relativeLuminance(hexA);
  const lumB = relativeLuminance(hexB);
  const lighter = Math.max(lumA, lumB);
  const darker = Math.min(lumA, lumB);
  return (lighter + 0.05) / (darker + 0.05);
}

const LIGHT = parseTokenBlock(GLOBALS_CSS, ":root");
const DARK = parseTokenBlock(GLOBALS_CSS, ".dark");

const SURFACES = ["--card", "--background", "--muted"] as const;

const TEXT_TOKENS = [
  "--oa-diamond-text",
  "--oa-gold-text",
  "--oa-generic-text",
  "--oa-hybrid-text",
  "--destructive",
  "--primary-text",
  "--foreground",
  "--card-foreground",
  "--muted-foreground",
] as const;

const NON_TEXT_TOKENS = ["--input", "--ring", "--oa-unknown", "--oa-closed"] as const;

const SEMANTIC_PAIRS = [
  ["--destructive-foreground", "--destructive"],
  ["--primary-foreground", "--primary"],
  ["--secondary-foreground", "--secondary"],
  ["--accent-foreground", "--accent"],
] as const;

describe("globals.css WCAG 2.2 contrast audit", () => {
  for (const [themeName, tokens] of [
    ["light", LIGHT],
    ["dark", DARK],
  ] as const) {
    describe(`${themeName} theme`, () => {
      it("meets SC 1.4.3 (>= 4.5:1) for OA text, destructive, and body tokens across surfaces", () => {
        for (const fgToken of TEXT_TOKENS) {
          const fg = resolveColor(fgToken, tokens, LIGHT);
          for (const bgToken of SURFACES) {
            const bg = resolveColor(bgToken, tokens, LIGHT);
            const ratio = contrastRatio(fg, bg);
            expect(
              ratio,
              `${themeName} ${fgToken} (${fg}) on ${bgToken} (${bg}) = ${ratio.toFixed(2)}:1`,
            ).toBeGreaterThanOrEqual(4.5);
          }
        }
      });

      it("meets SC 1.4.3 (>= 4.5:1) for semantic foreground/background pairs", () => {
        for (const [fgToken, bgToken] of SEMANTIC_PAIRS) {
          const fg = resolveColor(fgToken, tokens, LIGHT);
          const bg = resolveColor(bgToken, tokens, LIGHT);
          const ratio = contrastRatio(fg, bg);
          expect(
            ratio,
            `${themeName} ${fgToken} (${fg}) on ${bgToken} (${bg}) = ${ratio.toFixed(2)}:1`,
          ).toBeGreaterThanOrEqual(4.5);
        }
      });

      it("meets SC 1.4.11 (>= 3.0:1) for control borders, focus rings, and OA status tokens", () => {
        for (const fgToken of NON_TEXT_TOKENS) {
          const fg = resolveColor(fgToken, tokens, LIGHT);
          for (const bgToken of SURFACES) {
            const bg = resolveColor(bgToken, tokens, LIGHT);
            const ratio = contrastRatio(fg, bg);
            expect(
              ratio,
              `${themeName} ${fgToken} (${fg}) on ${bgToken} (${bg}) = ${ratio.toFixed(2)}:1`,
            ).toBeGreaterThanOrEqual(3.0);
          }
        }
      });
    });
  }

  it("wires ACCESS_TEXT and outline buttons to text-safe and interactive border tokens", () => {
    expect(ACCESS_TEXT.gold).toBe("text-(--oa-gold-text)");
    expect(ACCESS_TEXT.diamond).toBe("text-(--oa-diamond-text)");
    expect(ACCESS_TEXT.generic).toBe("text-(--oa-generic-text)");
    expect(ACCESS_TEXT.hybrid).toBe("text-(--oa-hybrid-text)");

    expect(buttonVariants({ variant: "outline" })).toContain("border-[var(--input)]");
    expect(buttonVariants({ variant: "outline" })).not.toContain("border-[var(--border)]");
  });

  it("keeps chart fills on the base luminance-ordered --oa-* palette", () => {
    expect(OA_TYPE_BARS.gold.bar).toBe("bg-(--oa-gold)");
    expect(OA_TYPE_BARS.diamond.bar).toBe("bg-(--oa-diamond)");
    expect(OA_TYPE_BARS.generic.bar).toBe("bg-(--oa-generic)");
    expect(OA_TYPE_BARS.hybrid.bar).toBe("bg-(--oa-hybrid)");
    expect(citedOaColor("gold")).toBe("var(--oa-gold)");
    expect(citedOaColor("diamond")).toBe("var(--oa-diamond)");
    expect(citedOaColor("hybrid")).toBe("var(--oa-hybrid)");
    expect(citedOaColor("unknown")).toBe("var(--oa-unknown)");
  });
});
