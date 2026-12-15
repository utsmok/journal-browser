import { describe, expect, it } from "vitest";

import { emptyTree } from "@/lib/mapper/query-tree";
import {
  addConcept,
  addTerm,
  conceptToTree,
  createConcept,
  emptyVocabulary,
  hasTerm,
  isRejected,
  mergeConcepts,
  moveTerm,
  readVocabulary,
  rejectTerm,
  removeConcept,
  removeTerm,
  renameConcept,
  type Vocabulary,
} from "@/lib/mapper/vocabulary";

function seeded(): Vocabulary {
  return readVocabulary({
    concepts: [
      {
        id: "c-1",
        name: "Blood pumps",
        terms: [
          { id: "v-1", text: "blood pump" },
          { id: "v-2", text: "blood pumps" },
        ],
        rejected: ["pumpkin"],
      },
      { id: "c-2", name: "Oxygenation", terms: [{ id: "v-3", text: "oxygenator" }], rejected: [] },
    ],
  });
}

describe("readVocabulary", () => {
  it("fills defaults for missing keys and drops junk entries", () => {
    expect(readVocabulary(null)).toEqual(emptyVocabulary());
    expect(readVocabulary({})).toEqual(emptyVocabulary());
    expect(readVocabulary({ concepts: [null, "x", { name: "Pumps" }] })).toEqual({
      concepts: [{ id: expect.any(String), name: "Pumps", terms: [], rejected: [] }],
    });
  });

  it("keeps terms with text and repairs missing ids", () => {
    const vocab = readVocabulary({
      concepts: [{ terms: [{ text: "  blood pump  " }, { id: "v-9" }, "nope"] }],
    });
    expect(vocab.concepts[0].terms).toEqual([{ id: expect.any(String), text: "blood pump" }]);
  });
});

describe("term edits", () => {
  it("addTerm trims, dedupes case-insensitively, and clears a rejection", () => {
    let vocab = seeded();
    vocab = addTerm(vocab, "c-1", "  roller pump ");
    expect(hasTerm(vocab.concepts[0], "roller pump")).toBe(true);
    vocab = addTerm(vocab, "c-1", "ROLLER PUMP");
    expect(vocab.concepts[0].terms).toHaveLength(3);
    vocab = addTerm(vocab, "c-1", "Pumpkin");
    expect(isRejected(vocab.concepts[0], "pumpkin")).toBe(false);
    expect(addTerm(vocab, "c-1", "   ")).toBe(vocab);
  });

  it("moveTerm relocates a term and drops a duplicate text", () => {
    let vocab = seeded();
    vocab = moveTerm(vocab, "v-3", "c-1");
    expect(vocab.concepts.find((c) => c.id === "c-2")?.terms).toHaveLength(0);
    expect(hasTerm(vocab.concepts[0], "oxygenator")).toBe(true);
    const movedBack = moveTerm(vocab, "v-3", "c-2");
    expect(movedBack.concepts.find((c) => c.id === "c-1")?.terms).toHaveLength(2);
    expect(movedBack.concepts.find((c) => c.id === "c-2")?.terms).toHaveLength(1);
    // A text the target already has collapses instead of duplicating.
    vocab = addTerm(vocab, "c-2", "oxygenator");
    vocab = moveTerm(vocab, "v-3", "c-2");
    expect(vocab.concepts.find((c) => c.id === "c-1")?.terms.map((t) => t.id)).toEqual([
      "v-1",
      "v-2",
    ]);
    expect(vocab.concepts.find((c) => c.id === "c-2")?.terms).toHaveLength(1);
    expect(moveTerm(vocab, "v-2", "c-1")).toBe(vocab);
  });

  it("removeTerm and rejectTerm touch only their concept", () => {
    let vocab = seeded();
    vocab = removeTerm(vocab, "c-1", "v-1");
    expect(vocab.concepts[0].terms.map((t) => t.id)).toEqual(["v-2"]);
    vocab = rejectTerm(vocab, "c-1", "Roller Pump");
    expect(isRejected(vocab.concepts[0], "roller pump")).toBe(true);
    expect(isRejected(vocab.concepts[1], "roller pump")).toBe(false);
    expect(rejectTerm(vocab, "c-1", "roller pump")).toBe(vocab);
  });
});

describe("concepts", () => {
  it("mergeConcepts moves terms and rejections, then drops the source", () => {
    let vocab = seeded();
    vocab = rejectTerm(vocab, "c-2", "sieve");
    vocab = mergeConcepts(vocab, "c-2", "c-1");
    expect(vocab.concepts.map((c) => c.id)).toEqual(["c-1"]);
    const merged = vocab.concepts[0];
    expect(merged.terms.map((t) => t.text)).toEqual(["blood pump", "blood pumps", "oxygenator"]);
    expect(merged.rejected).toEqual(["pumpkin", "sieve"]);
    expect(mergeConcepts(vocab, "c-1", "c-1")).toBe(vocab);
  });

  it("renameConcept, removeConcept, and addConcept behave", () => {
    let vocab = seeded();
    vocab = renameConcept(vocab, "c-1", "Pumps");
    expect(vocab.concepts[0].name).toBe("Pumps");
    vocab = removeConcept(vocab, "c-2");
    expect(vocab.concepts).toHaveLength(1);
    vocab = addConcept(vocab, "Membranes");
    expect(vocab.concepts[1].name).toBe("Membranes");
  });

  it("createConcept trims and dedupes its terms", () => {
    const vocab = createConcept(seeded(), "Membranes", [
      " oxygenator ",
      "oxygenator",
      "",
      "membrane",
    ]);
    const created = vocab.concepts[2];
    expect(created.name).toBe("Membranes");
    expect(created.terms.map((t) => t.text)).toEqual(["oxygenator", "membrane"]);
  });
});

describe("conceptToTree", () => {
  it("appends a block with the concept's terms", () => {
    const tree = conceptToTree(emptyTree(), seeded().concepts[0]);
    expect(tree.concepts).toHaveLength(1);
    expect(tree.concepts[0].label).toBe("Blood pumps");
    expect(tree.concepts[0].terms.map((t) => t.text)).toEqual(["blood pump", "blood pumps"]);
  });

  it("replaces the terms of an existing block with the same label", () => {
    const tree = conceptToTree(emptyTree(), seeded().concepts[0]);
    const next = conceptToTree(tree, {
      id: "c-1",
      name: "Blood pumps",
      terms: [{ id: "v-5", text: "roller pump" }],
      rejected: [],
    });
    expect(next.concepts).toHaveLength(1);
    expect(next.concepts[0].terms.map((t) => t.text)).toEqual(["roller pump"]);
  });

  it("keeps an empty concept as a visible empty block; unnamed never merge", () => {
    const empty = conceptToTree(emptyTree(), { id: "c-1", name: "", terms: [], rejected: [] });
    expect(empty.concepts).toHaveLength(1);
    expect(empty.concepts[0].terms).toHaveLength(1);
    expect(empty.concepts[0].terms[0].text).toBe("");
    const again = conceptToTree(empty, { id: "c-2", name: "", terms: [], rejected: [] });
    expect(again.concepts).toHaveLength(2);
  });
});
