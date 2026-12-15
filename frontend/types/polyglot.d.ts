/** Ambient types for @iebh/polyglot (ships no declarations). */

declare module "@iebh/polyglot" {
  export function translate(
    query: string,
    engine: string,
    options?: Record<string, unknown>,
  ): string;
  export function translateAll(
    query: string,
    options?: Record<string, unknown>,
  ): Record<string, string>;
  export function parse(query: string, options?: Record<string, unknown>): unknown;
  const polyglot: {
    translate: typeof translate;
    translateAll: typeof translateAll;
    parse: typeof parse;
  };
  export default polyglot;
}
