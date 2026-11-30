import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

/**
 * Every literal key a translator reads must exist in the message file of its
 * namespace. next-intl renders a missing key as its own path
 * ("authors.cards.researchOutputs"), which no type check catches. The check
 * binds each `const t = useTranslations("ns")` (or getTranslations) in a
 * file, then resolves every `t("literal.key")` against messages/en/<ns>.json.
 * A file may bind one name in several components with different namespaces,
 * so a key passes when any binding of that name resolves it. Keys built at
 * runtime (`t(\`a.${x}\`)` or `t("a." + x)`) are out of scope.
 */

const ROOT = path.resolve(import.meta.dirname, "..");
const MESSAGES_DIR = path.join(ROOT, "messages", "en");
const SOURCE_DIRS = ["app", "components", "lib", "hooks"];

const messages: Record<string, unknown> = Object.fromEntries(
  fs
    .readdirSync(MESSAGES_DIR)
    .filter((name) => name.endsWith(".json"))
    .map((name) => [
      name.replace(/\.json$/, ""),
      JSON.parse(fs.readFileSync(path.join(MESSAGES_DIR, name), "utf8")),
    ]),
);

function resolves(namespace: string, key: string): boolean {
  let node: unknown = messages;
  for (const part of [...namespace.split("."), ...key.split(".")]) {
    if (node === null || typeof node !== "object") return false;
    node = (node as Record<string, unknown>)[part];
  }
  return node !== undefined;
}

function sourceFiles(dir: string, out: string[] = []): string[] {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) sourceFiles(full, out);
    else if (/\.tsx?$/.test(entry.name) && !/\.(test|spec)\.tsx?$/.test(entry.name)) out.push(full);
  }
  return out;
}

const BINDING_RE =
  /(?:const|let)\s+(\w+)\s*=\s*(?:await\s+)?(?:useTranslations|getTranslations)\(\s*["'`]([\w.]+)["'`]\s*\)/g;

function missingKeys(file: string): string[] {
  const source = fs.readFileSync(file, "utf8");
  const bindings = new Map<string, string[]>();
  for (const match of source.matchAll(BINDING_RE)) {
    bindings.set(match[1], [...(bindings.get(match[1]) ?? []), match[2]]);
  }
  const missing: string[] = [];
  for (const [name, namespaces] of bindings) {
    // `t("key"` or `t.rich("key"`, not `x.t(` or `foot(`; a key that ends in
    // "." is the literal head of a key built at runtime.
    const call = new RegExp(
      `(?<![\\w.])${name}(?:\\.(?:rich|markup|raw|has))?\\(\\s*["']([\\w.]+)["']`,
      "g",
    );
    for (const match of source.matchAll(call)) {
      const key = match[1];
      if (key.endsWith(".")) continue;
      if (!namespaces.some((ns) => resolves(ns, key))) {
        missing.push(`${path.relative(ROOT, file)}: ${namespaces.join("|")}.${key}`);
      }
    }
  }
  return missing;
}

describe("message keys", () => {
  it("resolves every literal key a translator reads", () => {
    const files = SOURCE_DIRS.flatMap((dir) => sourceFiles(path.join(ROOT, dir)));
    expect(files.length).toBeGreaterThan(50);
    expect(files.flatMap(missingKeys)).toEqual([]);
  });
});
