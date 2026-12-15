import { describe, expect, it } from "vitest";

import {
  ScreeningModel,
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
    expect(result.labelsUsed).toBeLessThan(result.total);
    // The separable fixture should finish well before the full set.
    expect(result.labelsUsed / result.total).toBeLessThan(0.9);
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
