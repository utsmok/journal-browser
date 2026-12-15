/** Query tree model and pure helpers for the query stage.

The tree is the project's `query_tree` JSONB: concept blocks of terms
(OR inside a block, AND between blocks) plus a flat NOT block. The
backend compiles it (`services/mapper/compile.py`); this module only
creates and edits the tree, so browser and server agree on the shape.
*/

export type TermMode = "phrase" | "stem";
export type TermField = "ta" | "title" | "abstract" | "fulltext";

export type QueryTerm = {
  id: string;
  text: string;
  field: TermField;
  mode: TermMode;
  enabled: boolean;
};

export type QueryConcept = {
  id: string;
  label: string;
  enabled: boolean;
  terms: QueryTerm[];
};

export type QueryTree = {
  concepts: QueryConcept[];
  not: { terms: QueryTerm[] };
};

/** Field choices for a term, in display order. */
export const TERM_FIELDS: { value: TermField; label: string }[] = [
  { value: "ta", label: "Title and abstract" },
  { value: "title", label: "Title" },
  { value: "abstract", label: "Abstract" },
  { value: "fulltext", label: "Full text" },
];

let counter = 0;

export function newId(prefix: string): string {
  counter += 1;
  return `${prefix}-${Date.now().toString(36)}-${counter}`;
}

function readTerm(raw: unknown): QueryTerm {
  const o = (raw ?? {}) as Record<string, unknown>;
  const field = TERM_FIELDS.some((f) => f.value === o.field) ? (o.field as TermField) : "ta";
  return {
    id: typeof o.id === "string" && o.id ? o.id : newId("t"),
    text: typeof o.text === "string" ? o.text : "",
    field,
    mode: o.mode === "stem" ? "stem" : "phrase",
    enabled: o.enabled !== false,
  };
}

/** Tolerant read of the stored JSONB (missing keys get defaults). */
export function readTree(raw: unknown): QueryTree {
  const obj = (raw ?? {}) as Record<string, unknown>;
  const concepts = Array.isArray(obj.concepts)
    ? obj.concepts.map((c) => {
        const o = (c ?? {}) as Record<string, unknown>;
        return {
          id: typeof o.id === "string" && o.id ? o.id : newId("b"),
          label: typeof o.label === "string" ? o.label : "",
          enabled: o.enabled !== false,
          terms: Array.isArray(o.terms) ? o.terms.map(readTerm) : [],
        };
      })
    : [];
  const notRaw = (obj.not ?? {}) as Record<string, unknown>;
  const terms = Array.isArray(notRaw.terms) ? notRaw.terms.map(readTerm) : [];
  return { concepts, not: { terms } };
}

export function emptyTree(): QueryTree {
  return { concepts: [], not: { terms: [] } };
}

export function newTerm(text = "", field: TermField = "ta", mode: TermMode = "phrase"): QueryTerm {
  return { id: newId("t"), text, field, mode, enabled: true };
}

export function newConcept(): QueryConcept {
  return { id: newId("b"), label: "", enabled: true, terms: [newTerm()] };
}

/** Every enabled term text in the tree (for suggestion filters). */
export function termTexts(tree: QueryTree): string[] {
  const texts: string[] = [];
  for (const concept of tree.concepts) {
    if (!concept.enabled) continue;
    for (const term of concept.terms) {
      if (term.enabled && term.text.trim()) texts.push(term.text.trim().toLowerCase());
    }
  }
  return texts;
}

/** True when no enabled term exists (backend compiles this to no filter). */
export function isEmptyTree(tree: QueryTree): boolean {
  return termTexts(tree).length === 0;
}

function mapConcept(
  tree: QueryTree,
  conceptId: string,
  fn: (concept: QueryConcept) => QueryConcept,
): QueryTree {
  return {
    ...tree,
    concepts: tree.concepts.map((c) => (c.id === conceptId ? fn(c) : c)),
  };
}

export function updateTerm(
  tree: QueryTree,
  termId: string,
  changes: Partial<QueryTerm>,
): QueryTree {
  const apply = (term: QueryTerm) => (term.id === termId ? { ...term, ...changes } : term);
  return {
    concepts: tree.concepts.map((c) => ({ ...c, terms: c.terms.map(apply) })),
    not: { terms: tree.not.terms.map(apply) },
  };
}

export function removeTerm(tree: QueryTree, termId: string): QueryTree {
  return {
    concepts: tree.concepts.map((c) => ({
      ...c,
      terms: c.terms.filter((t) => t.id !== termId),
    })),
    not: { terms: tree.not.terms.filter((t) => t.id !== termId) },
  };
}

export function addTermToConcept(tree: QueryTree, conceptId: string, term: QueryTerm): QueryTree {
  return mapConcept(tree, conceptId, (c) => ({ ...c, terms: [...c.terms, term] }));
}

export function addNotTerm(tree: QueryTree, term: QueryTerm): QueryTree {
  return { ...tree, not: { terms: [...tree.not.terms, term] } };
}
