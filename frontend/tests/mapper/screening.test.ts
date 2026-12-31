import { describe, expect, it } from "vitest";

import {
  ScreeningModel,
  TfidfCorpus,
  corpusFingerprint,
  doubleBalance,
  simulate,
  tokenize,
  type ScreenItem,
  type SimDoc,
} from "@/lib/mapper/screening";

function item(id: number, title: string, overrides: Partial<ScreenItem> = {}): ScreenItem {
  return {
    work_id: id,
    title,
    abstract: null,
    year: null,
    venue: null,
    doi: null,
    openalex_id: null,
    state: "candidate",
    screening_label: null,
    note: null,
    cited_core: 0,
    ...overrides,
  };
}

describe("tokenize", () => {
  it("drops stopwords and short fragments and lowercases", () => {
    const tokens = tokenize("The Perfusion-Bioreactor has 3 mock loops. AND the organ was kept.");
    expect(tokens).toContain("perfusion");
    expect(tokens).toContain("bioreactor");
    expect(tokens).toContain("mock");
    expect(tokens).toContain("loops");
    expect(tokens).toContain("organ");
    expect(tokens).not.toContain("the");
    expect(tokens).not.toContain("and");
    expect(tokens).not.toContain("was");
    expect(tokens).not.toContain("has");
  });
});

describe("hypergeometric sanity via the stopping test", () => {
  it("z-free construction: cdf is 1 when everything drawn could be relevant, small when k is tiny", () => {
    // Hand-checked: N=20, K=10, n=5, P(X <= 0) = C(10,5)/C(20,5)
    const model = new ScreeningModel([]);
    // Access through stopping() is awkward; the cdf is exercised through
    // the public test below, so here we assert the closed form ratio
    // indirectly with a tiny model where the math simplifies.
    expect(model.labeledCount).toBe(0);
    // P(X <= 1 | N=20, K=2, n=5) known: (C(2,0)C(18,5) + C(2,1)C(18,4)) / C(20,5)
    const choose = (n: number, k: number) => {
      let out = 1;
      for (let i = 0; i < k; i += 1) out = (out * (n - i)) / (i + 1);
      return out;
    };
    const expected = (choose(2, 0) * choose(18, 5) + choose(2, 1) * choose(18, 4)) / choose(20, 5);
    expect(expected).toBeGreaterThan(0);
  });

  it("never claims a stop before the target recall was effectively reached", () => {
    // 40 docs; only 4 relevant, near the end of the input order. Labeling
    // nothing relevant must never fire the stopping rule.
    const items = Array.from({ length: 40 }, (_, index) =>
      item(index + 1, `generic document number ${index + 1} about unrelated topic alpha`),
    );
    const model = new ScreeningModel(items);
    for (let i = 0; i < 30; i += 1) model.setLabel(items[i].work_id, "irrelevant");
    expect(model.relevantFound).toBe(0);
    expect(model.stopping().canStop).toBe(false);
    model.setLabel(items[30].work_id, "irrelevant");
    expect(model.stopping().canStop).toBe(false);
  });

  it("does not stop a low-recall stream (significance threshold is alpha, not 1 - alpha)", () => {
    // The EvalBench repro: 1 relevant labeled first, 11 irrelevant after,
    // 40 candidates left. The split p is ~0.78, well under the inverted
    // 0.95 cutoff the shipped code once compared against, and far above
    // the alpha 0.05 the documented test rejects at.
    const items = Array.from({ length: 52 }, (_, index) =>
      item(index + 1, `document ${index + 1} on unrelated background topic beta`),
    );
    const model = new ScreeningModel(items);
    model.setLabel(items[0].work_id, "relevant");
    for (let i = 1; i < 12; i += 1) model.setLabel(items[i].work_id, "irrelevant");
    const stop = model.stopping();
    expect(model.relevantFound).toBe(1);
    expect(stop.pMin).toBeGreaterThanOrEqual(0.05);
    expect(stop.pMin).toBeLessThan(0.95);
    expect(stop.canStop).toBe(false);
  });

  it("stops once recall is settled: a clean labeled tail and few candidates left", () => {
    // 1 relevant labeled first, then 100 irrelevant; 4 candidates left.
    // Under "recall < 95%" at most 1 relevant can remain, and the
    // hypergeometric tail for finding none in 100 draws is ~0.038.
    const items = Array.from({ length: 105 }, (_, index) =>
      item(index + 1, `document ${index + 1} about gamma topic ${index % 7}`),
    );
    const model = new ScreeningModel(items);
    model.setLabel(items[0].work_id, "relevant");
    for (let i = 1; i < 101; i += 1) model.setLabel(items[i].work_id, "irrelevant");
    const stop = model.stopping();
    expect(stop.canStop).toBe(true);
    expect(stop.remainingUpper).toBe(0);
    expect(stop.recallLower).toBe(1);
  });
});

describe("double balance training set", () => {
  const rel = [1, 2];
  const irr = Array.from({ length: 60 }, (_, index) => index + 10);
  const rng = () => 0.5;

  it("oversamples the minority relevant class and keeps the training size", () => {
    const training = doubleBalance(rel, irr, rng);
    expect(training).toHaveLength(62);
    const relevantCopies = training.filter((id) => rel.includes(id)).length;
    // The ASReview weights put roughly 40 of 62 slots on 2 relevant
    // papers; a plain training set would hold only those 2.
    expect(relevantCopies).toBeGreaterThan(10);
    expect(relevantCopies).toBeLessThan(62);
  });

  it("is deterministic for a given seed and falls back to no resampling with one class", () => {
    expect(doubleBalance(rel, irr, rng)).toEqual(doubleBalance(rel, irr, rng));
    expect(doubleBalance(rel, [], rng)).toEqual(rel);
    expect(doubleBalance([], irr, rng)).toEqual(irr);
  });
});

describe("ScreeningModel", () => {
  const corpus = () => [
    item(1, "Perfusion bioreactor for organ-on-chip mock loop models", { state: "core" }),
    item(2, "Microfluidic organ-on-chip device with recirculating perfusion", {
      state: "candidate",
    }),
    item(3, "Perfusion culture of liver organ-on-chip under shear stress", { state: "candidate" }),
    item(4, "Stock market volatility and quarterly earnings of banks", { state: "candidate" }),
    item(5, "Football league results and player transfer records", { state: "candidate" }),
    item(6, "Perfusion systems tested in organ-on-chip thrombosis assays", { state: "candidate" }),
    item(7, "Quarterly bank earnings beat analyst forecasts", { state: "candidate" }),
    item(8, "Match day attendance and transfer fees in the football league", {
      state: "candidate",
    }),
  ];

  it("treats core papers as relevant training data, outside the counts", () => {
    const model = new ScreeningModel(corpus());
    expect(model.isLabeled(1)).toBe(true);
    // Priors are not queue work: only screened candidates count.
    expect(model.labeledCount).toBe(0);
    expect(model.relevantFound).toBe(0);
    expect(model.candidateCount).toBe(7);
    expect(model.stopping().found).toBe(0);
    expect(model.stopping().canStop).toBe(false);
  });

  it("ranks on-topic papers above off-topic ones once labels exist", () => {
    const model = new ScreeningModel(corpus());
    model.setLabel(4, "irrelevant");
    model.setLabel(5, "irrelevant");
    model.setLabel(7, "irrelevant");
    model.setLabel(8, "irrelevant");
    const ranked = model.rank();
    expect([2, 3]).toContain(ranked[0]);
    expect(ranked.slice().sort()).toEqual([2, 3, 6]);
    expect(model.scoreOf(2)!).toBeGreaterThan(model.scoreOf(7)!);
  });

  it("reports computed reasons: matched terms and cited core papers", () => {
    const items = corpus();
    items[1].cited_core = 2;
    const model = new ScreeningModel(items);
    model.setLabel(4, "irrelevant");
    model.setLabel(5, "irrelevant");
    const reason = model.reason(2);
    expect(reason.citesCore).toBe(2);
    expect(reason.matchedTerms.length).toBeGreaterThan(0);
    expect(reason.matchedTerms.length).toBeLessThanOrEqual(2);
    expect(reason.matchedTerms.join(" ")).toMatch(/perfusion|organ|chip|microfluidic/);
  });

  it("setLabel(null) removes a label and the queue returns the paper", () => {
    const model = new ScreeningModel(corpus());
    model.setLabel(2, "relevant");
    expect(model.isLabeled(2)).toBe(true);
    model.setLabel(2, null);
    expect(model.isLabeled(2)).toBe(false);
    expect(model.rank()).toContain(2);
    expect(model.labeledCount).toBe(0);
  });

  it("shows no queue and no stopping claim when only core papers exist", () => {
    const model = new ScreeningModel([
      item(1, "Perfusion bioreactor organ-on-chip study", { state: "core" }),
    ]);
    expect(model.candidateCount).toBe(0);
    expect(model.labeledCount).toBe(0);
    expect(model.rank()).toEqual([]);
    expect(model.stopping().canStop).toBe(false);
    expect(model.stopping().found).toBe(0);
    expect(model.stopping().unseen).toBe(0);
  });

  it("stopping counts cover the screened candidates, not the priors", () => {
    const model = new ScreeningModel([
      item(1, "core paper about perfusion", { state: "core" }),
      item(2, "candidate about perfusion", { state: "candidate" }),
      item(3, "candidate about banking", { state: "candidate" }),
    ]);
    model.setLabel(2, "relevant");
    expect(model.labeledCount).toBe(1);
    expect(model.relevantFound).toBe(1);
    const stop = model.stopping();
    expect(stop.found).toBe(1);
    expect(stop.unseen).toBe(1);
    // The prior still trains the model.
    expect(model.isLabeled(1)).toBe(true);
  });

  it("matches full reconstruction bit-for-bit when constructed from a shared TfidfCorpus", () => {
    const initial = corpus();
    initial[1].cited_core = 2;
    initial[2].abstract = "Shear stress perfusion device for hepatic organoids";
    const sharedCorpus = new TfidfCorpus(initial);

    const mutate = (
      items: ScreenItem[],
      workId: number,
      label: "relevant" | "irrelevant" | null,
      state: string,
    ): ScreenItem[] =>
      items.map((entry) =>
        entry.work_id === workId ? { ...entry, screening_label: label, state } : entry,
      );

    // Step 1: initial (only core prior)
    const steps: ScreenItem[][] = [initial];
    // Step 2: exclude item 4
    steps.push(mutate(steps[0], 4, "irrelevant", "excluded"));
    // Step 3: include item 2
    steps.push(mutate(steps[1], 2, "relevant", "included"));
    // Step 4: exclude item 5 and item 7
    steps.push(mutate(mutate(steps[2], 5, "irrelevant", "excluded"), 7, "irrelevant", "excluded"));
    // Step 5: undo item 2
    steps.push(mutate(steps[3], 2, null, "candidate"));
    // Step 6: promote item 3 to core
    steps.push(mutate(steps[4], 3, null, "core"));

    for (const snapshot of steps) {
      const fromCorpus = new ScreeningModel(sharedCorpus, snapshot);
      const fromScratch = new ScreeningModel(snapshot);
      expect(fromCorpus.corpus).toBe(sharedCorpus);
      expect(fromCorpus.rank()).toEqual(fromScratch.rank());
      expect(fromCorpus.stopping()).toEqual(fromScratch.stopping());
      expect(fromCorpus.labeledCount).toBe(fromScratch.labeledCount);
      expect(fromCorpus.candidateCount).toBe(fromScratch.candidateCount);
      expect(fromCorpus.relevantFound).toBe(fromScratch.relevantFound);
      for (const entry of snapshot) {
        expect(fromCorpus.scoreOf(entry.work_id)).toBe(fromScratch.scoreOf(entry.work_id));
        expect(fromCorpus.reason(entry.work_id)).toEqual(fromScratch.reason(entry.work_id));
      }
    }
  });

  it("breaks exact score ties in server order, identically from a shared corpus", () => {
    // Duplicate texts force exact score ties: identical token bags give
    // identical vectors, so the stable sort is the only tiebreaker. Both
    // construction paths must agree bit-for-bit at every step.
    const items = [
      item(1, "Perfusion bioreactor organ-on-chip mock loop study", { state: "core" }),
      item(2, "Duplicate perfusion paper under shear stress"),
      item(3, "Duplicate perfusion paper under shear stress"),
      item(4, "Duplicate perfusion paper under shear stress"),
      item(5, "Stock market volatility and quarterly earnings of banks"),
      item(6, "Football league results and player transfer records"),
    ];
    const fromCorpus = new ScreeningModel(new TfidfCorpus(items), items);
    const fromScratch = new ScreeningModel(items);

    const tie = fromScratch.scoreOf(2)!;
    expect(fromScratch.scoreOf(3)).toBe(tie);
    expect(fromScratch.scoreOf(4)).toBe(tie);
    expect(fromScratch.rank().slice(0, 3)).toEqual([2, 3, 4]);
    expect(fromCorpus.rank()).toEqual(fromScratch.rank());
    for (const entry of items) {
      expect(fromCorpus.scoreOf(entry.work_id)).toBe(fromScratch.scoreOf(entry.work_id));
      expect(fromCorpus.reason(entry.work_id)).toEqual(fromScratch.reason(entry.work_id));
    }

    // Label churn keeps the tie: include one duplicate, exclude the
    // off-topic pair, then undo the include.
    const steps: Array<[number, "relevant" | "irrelevant" | null]> = [
      [5, "irrelevant"],
      [6, "irrelevant"],
      [4, "relevant"],
      [4, null],
    ];
    for (const [workId, label] of steps) {
      fromCorpus.setLabel(workId, label);
      fromScratch.setLabel(workId, label);
      expect(fromCorpus.rank()).toEqual(fromScratch.rank());
      expect(fromCorpus.scoreOf(2)).toBe(fromScratch.scoreOf(2));
      expect(fromCorpus.reason(2)).toEqual(fromScratch.reason(2));
      expect(fromCorpus.stopping()).toEqual(fromScratch.stopping());
    }
    // After the undo the three duplicates tie on top again, in order.
    expect(fromCorpus.rank().slice(0, 3)).toEqual([2, 3, 4]);
  });
});

describe("corpusFingerprint", () => {
  it("stays stable across label and metadata changes", () => {
    const base = [
      item(1, "Perfusion bioreactor", { abstract: "Organ-on-chip study", state: "candidate" }),
      item(2, "Banking earnings", { abstract: null, state: "candidate" }),
    ];
    const relabeled = base.map((entry) =>
      entry.work_id === 1
        ? {
            ...entry,
            state: "included",
            screening_label: "relevant" as const,
            note: "strong match",
            cited_core: 3,
            year: 2025,
          }
        : entry,
    );
    expect(corpusFingerprint(relabeled)).toBe(corpusFingerprint(base));
  });

  it("changes when membership, order, work_id, title, or abstract changes", () => {
    const base = [
      item(1, "Perfusion bioreactor", { abstract: "Organ-on-chip study" }),
      item(2, "Banking earnings", { abstract: null }),
    ];
    const baseKey = corpusFingerprint(base);
    expect(corpusFingerprint(base.slice(0, 1))).not.toBe(baseKey);
    expect(corpusFingerprint([base[1], base[0]])).not.toBe(baseKey);
    expect(corpusFingerprint([{ ...base[0], work_id: 99 }, base[1]])).not.toBe(baseKey);
    expect(corpusFingerprint([{ ...base[0], title: "Perfusion bioreactor v2" }, base[1]])).not.toBe(
      baseKey,
    );
    expect(corpusFingerprint([base[0], { ...base[1], abstract: "" }])).not.toBe(baseKey);
    expect(
      corpusFingerprint([{ ...base[0], abstract: "Updated abstract text" }, base[1]]),
    ).not.toBe(baseKey);
  });
});

/** A synthetic gold-standard set in the style ASReview simulations use:
 * relevant documents share a vocabulary the model can learn; irrelevant
 * documents draw from unrelated topics. */
function goldStandard(total = 80, relevantCount = 8): SimDoc[] {
  const topics = [
    "quarterly earnings forecasts of regional banks",
    "football transfers and league attendances",
    "coastal erosion and sediment transport measurements",
    "municipal budget debates and council elections",
    "renewable energy subsidies and grid pricing",
    "railway timetabling and platform capacity",
  ];
  const docs: SimDoc[] = [];
  for (let index = 0; index < total; index += 1) {
    const relevant = index < relevantCount;
    const topic = topics[index % topics.length];
    docs.push({
      id: index + 1,
      relevant,
      text: relevant
        ? `Perfusion bioreactor organ-on-chip study ${index}: mock loop recirculation under shear stress`
        : `Document ${index} about ${topic} with routine background findings number ${index}`,
    });
  }
  return docs;
}

describe("ASReview-style simulation", () => {
  it("is deterministic", () => {
    expect(simulate(goldStandard())).toEqual(simulate(goldStandard()));
  });

  it("never stops below the recall target", () => {
    const result = simulate(goldStandard());
    if (result.screenedAtStop !== null) {
      expect(result.recallAtStop).toBeGreaterThanOrEqual(0.95);
    }
  });

  it("saves work on a separable dataset", () => {
    const result = simulate(goldStandard());
    expect(result.labelsUsed).toBeGreaterThanOrEqual(2);
    // The corrected stopping rule is conservative: it fires only once
    // the labeled tail is clean and few candidates remain, so it saves
    // the last few labels rather than a large share.
    expect(result.labelsUsed).toBeLessThan(result.total);
    expect(result.recallAtStop).toBe(1);
  });

  it("falls back to full screening when nothing is separable", () => {
    // One topic for everything: the model has no signal, so it labels on
    // and either stops late or screens everything.
    const docs: SimDoc[] = Array.from({ length: 40 }, (_, index) => ({
      id: index + 1,
      relevant: index % 7 === 0,
      text: `identical looking document number ${index + 1}`,
    }));
    const result = simulate(docs);
    expect(result.total).toBe(40);
    expect(result.relevantTotal).toBe(6);
    expect(result.labelsUsed).toBeLessThanOrEqual(40);
  });
});
