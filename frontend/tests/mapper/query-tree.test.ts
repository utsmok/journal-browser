import { describe, expect, it } from "vitest";

import {
  addNotTerm,
  addTermToConcept,
  emptyTree,
  isEmptyTree,
  newConcept,
  newTerm,
  readTree,
  removeTerm,
  termTexts,
  updateTerm,
  type QueryTree,
} from "@/lib/mapper/query-tree";

describe("readTree", () => {
  it("fills defaults for missing keys", () => {
    expect(readTree(null)).toEqual(emptyTree());
    expect(readTree({ concepts: [{ terms: [{ text: "renal" }] }] })).toEqual({
      concepts: [
        {
          id: expect.any(String),
          label: "",
          enabled: true,
          terms: [
            { id: expect.any(String), text: "renal", field: "ta", mode: "phrase", enabled: true },
          ],
        },
      ],
      not: { terms: [] },
    });
  });

  it("keeps known ids and fields", () => {
    const stored = {
      concepts: [
        {
          id: "b1",
          label: "Renal",
          enabled: false,
          terms: [{ id: "t1", text: "renal", field: "title", mode: "stem" }],
        },
      ],
      not: { terms: [{ id: "n1", text: "in silico", enabled: false }] },
    };
    const tree = readTree(stored);
    expect(tree.concepts[0]).toMatchObject({ id: "b1", label: "Renal", enabled: false });
    expect(tree.concepts[0].terms[0]).toMatchObject({
      id: "t1",
      field: "title",
      mode: "stem",
      enabled: true,
    });
    expect(tree.not.terms[0]).toMatchObject({ id: "n1", enabled: false });
  });

  it("rejects unknown field values", () => {
    const tree = readTree({
      concepts: [{ terms: [{ text: "x", field: "weird", mode: "weird" }] }],
    });
    expect(tree.concepts[0].terms[0].field).toBe("ta");
    expect(tree.concepts[0].terms[0].mode).toBe("phrase");
  });
});

describe("tree edits", () => {
  const tree: QueryTree = readTree({
    concepts: [{ id: "b1", label: "Renal", terms: [{ id: "t1", text: "renal", mode: "stem" }] }],
    not: { terms: [] },
  });

  it("adds a term to a concept", () => {
    const next = addTermToConcept(tree, "b1", newTerm("dialysis", "ta", "stem"));
    expect(next.concepts[0].terms).toHaveLength(2);
    expect(next.concepts[0].terms[1].text).toBe("dialysis");
    expect(tree.concepts[0].terms).toHaveLength(1); // original untouched
  });

  it("updates and removes terms across blocks and NOT", () => {
    const withNot = addNotTerm(tree, newTerm("in silico"));
    const notId = withNot.not.terms[0].id;
    const changed = updateTerm(withNot, notId, { enabled: false, mode: "stem" });
    expect(changed.not.terms[0]).toMatchObject({ enabled: false, mode: "stem" });
    expect(changed.concepts[0].terms[0].enabled).toBe(true);
    const removed = removeTerm(changed, notId);
    expect(removed.not.terms).toHaveLength(0);
    const removedConceptTerm = removeTerm(removed, "t1");
    expect(removedConceptTerm.concepts[0].terms).toHaveLength(0);
    expect(isEmptyTree(removedConceptTerm)).toBe(true);
  });

  it("termTexts skips disabled and empty terms", () => {
    const t = addTermToConcept(tree, "b1", newTerm("  Dialysis  ", "ta", "stem"));
    const next = updateTerm(t, "t1", { enabled: false });
    expect(termTexts(next)).toEqual(["dialysis"]);
    expect(isEmptyTree(next)).toBe(false);
  });

  it("newConcept starts with one enabled term", () => {
    const c = newConcept();
    expect(c.enabled).toBe(true);
    expect(c.terms).toHaveLength(1);
    expect(c.terms[0].enabled).toBe(true);
  });
});
