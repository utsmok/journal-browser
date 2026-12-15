/** Vocabulary model and pure helpers for the vocabulary stage.

The project stores the vocabulary as JSONB on `vocabulary`:
`{ concepts: [{ id, name, terms: [{ id, text }], rejected: [text] }] }`.
The backend reads `concepts[].name` and `concepts[].terms[].text` (term
checks, keyness, missing concepts); the rest of the shape is owned here.
`rejected` remembers dismissed synonym suggestions so they stay hidden
after a reload. */

import { newId, newTerm, type QueryConcept, type QueryTree } from "@/lib/mapper/query-tree";

export type VocabTerm = { id: string; text: string };

export type VocabConcept = {
  id: string;
  name: string;
  terms: VocabTerm[];
  rejected: string[];
};

export type Vocabulary = { concepts: VocabConcept[] };

export function emptyVocabulary(): Vocabulary {
  return { concepts: [] };
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim() !== "";
}

/** Tolerant read of the stored JSONB; unknown shapes are skipped. */
export function readVocabulary(raw: unknown): Vocabulary {
  const obj = (raw ?? {}) as Record<string, unknown>;
  if (!Array.isArray(obj.concepts)) return emptyVocabulary();
  const out: VocabConcept[] = [];
  for (const entry of obj.concepts) {
    if (entry === null || typeof entry !== "object") continue;
    const o = entry as Record<string, unknown>;
    const terms: VocabTerm[] = Array.isArray(o.terms)
      ? o.terms.flatMap((term) => {
          const t = (term ?? {}) as Record<string, unknown>;
          return isText(t.text)
            ? [{ id: isText(t.id) ? t.id : newId("v"), text: t.text.trim() }]
            : [];
        })
      : [];
    const rejected = Array.isArray(o.rejected)
      ? o.rejected.filter((t): t is string => isText(t))
      : [];
    out.push({
      id: isText(o.id) ? o.id : newId("c"),
      name: typeof o.name === "string" ? o.name : "",
      terms,
      rejected,
    });
  }
  return { concepts: out };
}

export function newVocabConcept(name = ""): VocabConcept {
  return { id: newId("c"), name, terms: [], rejected: [] };
}

/** Adds a concept with trimmed, deduplicated terms in one step (used
 * by phrase assignment and the missing-concepts panel). */
export function createConcept(vocab: Vocabulary, name: string, texts: string[] = []): Vocabulary {
  const terms: VocabTerm[] = [];
  const seen = new Set<string>();
  for (const text of texts) {
    const clean = text.trim();
    const lowered = clean.toLowerCase();
    if (!clean || seen.has(lowered)) continue;
    seen.add(lowered);
    terms.push(newVocabTerm(clean));
  }
  return {
    ...vocab,
    concepts: [...vocab.concepts, { id: newId("c"), name, terms, rejected: [] }],
  };
}

export function newVocabTerm(text: string): VocabTerm {
  return { id: newId("v"), text };
}

export function addConcept(vocab: Vocabulary, name = ""): Vocabulary {
  return { ...vocab, concepts: [...vocab.concepts, newVocabConcept(name)] };
}

export function renameConcept(vocab: Vocabulary, conceptId: string, name: string): Vocabulary {
  return {
    ...vocab,
    concepts: vocab.concepts.map((c) => (c.id === conceptId ? { ...c, name } : c)),
  };
}

export function removeConcept(vocab: Vocabulary, conceptId: string): Vocabulary {
  return { ...vocab, concepts: vocab.concepts.filter((c) => c.id !== conceptId) };
}

export function hasTerm(concept: VocabConcept, text: string): boolean {
  const lowered = text.trim().toLowerCase();
  return concept.terms.some((t) => t.text.toLowerCase() === lowered);
}

export function isRejected(concept: VocabConcept, text: string): boolean {
  return concept.rejected.includes(text.trim().toLowerCase());
}

/** Adds a term unless the concept already has it; accepting re-adds a
 * previously rejected suggestion (removed from `rejected`). */
export function addTerm(vocab: Vocabulary, conceptId: string, text: string): Vocabulary {
  const clean = text.trim();
  if (!clean) return vocab;
  const concept = vocab.concepts.find((c) => c.id === conceptId);
  if (!concept || hasTerm(concept, clean)) return vocab;
  const lowered = clean.toLowerCase();
  return {
    ...vocab,
    concepts: vocab.concepts.map((c) =>
      c.id === conceptId
        ? {
            ...c,
            terms: [...c.terms, newVocabTerm(clean)],
            rejected: c.rejected.filter((t) => t !== lowered),
          }
        : c,
    ),
  };
}

export function removeTerm(vocab: Vocabulary, conceptId: string, termId: string): Vocabulary {
  return {
    ...vocab,
    concepts: vocab.concepts.map((c) =>
      c.id === conceptId ? { ...c, terms: c.terms.filter((t) => t.id !== termId) } : c,
    ),
  };
}

/** Moves a term to another concept; a duplicate text in the target is
 * dropped rather than copied. */
export function moveTerm(vocab: Vocabulary, termId: string, toConceptId: string): Vocabulary {
  let moving: VocabTerm | null = null;
  let fromId: string | null = null;
  for (const concept of vocab.concepts) {
    const term = concept.terms.find((t) => t.id === termId);
    if (term) {
      moving = term;
      fromId = concept.id;
      break;
    }
  }
  if (!moving || !fromId || fromId === toConceptId) return vocab;
  return {
    ...vocab,
    concepts: vocab.concepts.map((c) => {
      if (c.id === fromId) return { ...c, terms: c.terms.filter((t) => t.id !== termId) };
      if (c.id === toConceptId) {
        if (hasTerm(c, moving.text)) return c;
        return { ...c, terms: [...c.terms, moving] };
      }
      return c;
    }),
  };
}

export function rejectTerm(vocab: Vocabulary, conceptId: string, text: string): Vocabulary {
  const lowered = text.trim().toLowerCase();
  if (!lowered) return vocab;
  const concept = vocab.concepts.find((c) => c.id === conceptId);
  if (!concept || concept.rejected.includes(lowered)) return vocab;
  return {
    ...vocab,
    concepts: vocab.concepts.map((c) =>
      c.id === conceptId ? { ...c, rejected: [...c.rejected, lowered] } : c,
    ),
  };
}

/** Moves every term and rejection of `fromId` into `intoId` (skipping
 * texts the target already has) and drops the source concept. */
export function mergeConcepts(vocab: Vocabulary, fromId: string, intoId: string): Vocabulary {
  if (fromId === intoId) return vocab;
  const from = vocab.concepts.find((c) => c.id === fromId);
  const into = vocab.concepts.find((c) => c.id === intoId);
  if (!from || !into) return vocab;
  const terms = [...into.terms];
  for (const term of from.terms) {
    if (!terms.some((t) => t.text.toLowerCase() === term.text.toLowerCase())) {
      terms.push(term);
    }
  }
  const rejected = [...new Set([...into.rejected, ...from.rejected])];
  return {
    concepts: vocab.concepts
      .filter((c) => c.id !== fromId)
      .map((c) => (c.id === intoId ? { ...c, terms, rejected } : c)),
  };
}

/** Puts a concept into the query tree as an OR block: a block with the
 * same label gets its terms replaced, otherwise a block is appended.
 * An empty concept yields an empty block so it stays visible in the
 * query stage. */
export function conceptToTree(tree: QueryTree, concept: VocabConcept): QueryTree {
  const terms = concept.terms.filter((t) => t.text.trim()).map((t) => newTerm(t.text.trim()));
  const block: QueryConcept = {
    id: newId("b"),
    label: concept.name,
    enabled: true,
    terms: terms.length > 0 ? terms : [newTerm()],
  };
  const existing = concept.name ? tree.concepts.find((c) => c.label === concept.name) : undefined;
  if (existing) {
    return {
      ...tree,
      concepts: tree.concepts.map((c) => (c.id === existing.id ? block : c)),
    };
  }
  return { ...tree, concepts: [...tree.concepts, block] };
}
