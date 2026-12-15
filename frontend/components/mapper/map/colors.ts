import type { Abstraction } from "./types";

export const ABSTRACTION_ORDER: Abstraction[] = [
  "in silico",
  "in vitro",
  "ex vivo",
  "in vivo",
  "clinical",
];

/** Okabe-Ito based, one hue per abstraction layer. */
export const ABSTRACTION_COLOR: Record<Abstraction, string> = {
  "in silico": "#0072B2",
  "in vitro": "#009E73",
  "ex vivo": "#CC79A7",
  "in vivo": "#A07800",
  clinical: "#64748b",
};

export const abstractionColor = (abstraction: string): string =>
  ABSTRACTION_COLOR[abstraction as Abstraction] ?? "#94a3b8";
