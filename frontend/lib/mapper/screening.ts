/**
 * Screening model for the browser: TF-IDF features, multinomial naive
 * Bayes (the ASReview default), certainty-based stopping, and the
 * computed facts behind each card's "why this ranks high" line. Pure
 * TypeScript, no DOM, so the simulation test runs the real model.
 *
 * Ranking is a pure function of the labeled set plus the item texts, so
 * a reload rebuilds the same queue from the server's labels; nothing
 * model-shaped is persisted. After every label the caller calls
 * `setLabel`, and `rank()`/`stopping()` reflect the retrained model.
 */

/** One screening-queue row, shaped like the backend's ScreeningItemOut. */
export type ScreenItem = {
  work_id: number;
  title: string;
  abstract: string | null;
  year: number | null;
  venue: string | null;
  doi: string | null;
  openalex_id: string | null;
  state: string;
  screening_label: "relevant" | "irrelevant" | null;
  note: string | null;
  cited_core: number;
};

/** The computed facts for one card, formatted into a sentence by the UI. */
export type ScreeningReason = { matchedTerms: string[]; citesCore: number };

/** Result of the CMH stopping test (Callaghan & Müller-Hansen 2020):
 * ranked quasi-sampling over the screened stream, hypergeometric p for
 * the null hypothesis "recall < target", stopped when p < 1 - confidence. */
export type Stopping = {
  /** Relevant papers labeled so far (rho_seen in the paper). */
  found: number;
  /** Papers not yet labeled. */
  unseen: number;
  /** Smallest p over the quasi-sampling splits. */
  pMin: number;
  /** Upper bound on the relevant papers left once the test rejects. */
  remainingUpper: number | null;
  /** Recall implied by that bound: found / (found + remainingUpper). */
  recallLower: number | null;
  target: number;
  /** 1 - alpha; the test rejects when pMin < 1 - confidence. */
  confidence: number;
  canStop: boolean;
};

export type StoppingOptions = {
  /** Target recall, 0.95 in the evaluations the design follows. */
  target?: number;
  /** 1 minus the confidence level, 0.05 by default. */
  alpha?: number;
};

const LOG_GAMMA_C = [
  76.18009172947146, -86.50532032941677, 24.01409824083091, -1.231739572450155,
  0.1208650973866179e-2, -0.5395239384953e-5,
];

function logGamma(x: number): number {
  const y = x - 1;
  let series = 0.99999999999980993;
  for (let i = 1; i <= LOG_GAMMA_C.length; i += 1) series += LOG_GAMMA_C[i - 1] / (y + i);
  const t = y + 5.5;
  return Math.log(2.5066282746310005 * series) + (y + 0.5) * Math.log(t) - t;
}

function logChoose(n: number, k: number): number {
  if (k < 0 || k > n) return -Infinity;
  return logGamma(n + 1) - logGamma(k + 1) - logGamma(n - k + 1);
}

/** P(X <= k) for X ~ Hypergeometric(population N, K relevant, draws n),
 * summed in log space over the pmf support. */
function hypergeomCdfLower(k: number, nTotal: number, kRelevant: number, draws: number): number {
  if (kRelevant <= 0) return 1;
  if (k < 0) return 0;
  const top = Math.min(k, draws, kRelevant);
  const logDenominator = logChoose(nTotal, draws);
  let logSum = -Infinity;
  const terms: number[] = [];
  for (let j = Math.max(0, draws - (nTotal - kRelevant)); j <= top; j += 1) {
    const logTerm =
      logChoose(kRelevant, j) + logChoose(nTotal - kRelevant, draws - j) - logDenominator;
    terms.push(logTerm);
    if (logTerm > logSum) logSum = logTerm;
  }
  let sum = 0;
  for (const logTerm of terms) sum += Math.exp(logTerm - logSum);
  return sum * Math.exp(logSum);
}

const STOPWORDS: Record<string, true> = {
  the: true,
  and: true,
  for: true,
  are: true,
  but: true,
  not: true,
  you: true,
  all: true,
  any: true,
  can: true,
  her: true,
  was: true,
  one: true,
  our: true,
  out: true,
  get: true,
  has: true,
  him: true,
  his: true,
  how: true,
  its: true,
  did: true,
  that: true,
  this: true,
  these: true,
  those: true,
  with: true,
  from: true,
  been: true,
  were: true,
  have: true,
  had: true,
  will: true,
  would: true,
  could: true,
  should: true,
  may: true,
  might: true,
  must: true,
  shall: true,
  into: true,
  than: true,
  then: true,
  them: true,
  they: true,
  there: true,
  what: true,
  when: true,
  where: true,
  which: true,
  while: true,
  whom: true,
  whose: true,
  why: true,
  your: true,
  also: true,
  more: true,
  most: true,
  other: true,
  some: true,
  such: true,
  only: true,
  same: true,
  too: true,
  very: true,
  just: true,
  between: true,
  both: true,
  each: true,
  few: true,
  after: true,
  before: true,
  during: true,
  through: true,
  under: true,
  above: true,
  below: true,
  further: true,
  here: true,
  again: true,
  once: true,
  their: true,
  about: true,
  against: true,
  because: true,
  being: true,
  does: true,
  doing: true,
  over: true,
  upon: true,
  among: true,
  along: true,
  onto: true,
  toward: true,
  towards: true,
  within: true,
  without: true,
  across: true,
  behind: true,
  beyond: true,
  either: true,
  neither: true,
  every: true,
  using: true,
  used: true,
  use: true,
  study: true,
  studies: true,
  results: true,
  result: true,
  conclusion: true,
  conclusions: true,
  however: true,
  thus: true,
  therefore: true,
  moreover: true,
  based: true,
};

/** Lowercase word tokens; drops stopwords and 1-2 letter fragments. */
export function tokenize(text: string): string[] {
  const matches = text.toLowerCase().match(/[a-z][a-z0-9]{2,}/g) ?? [];
  return matches.filter((token) => !STOPWORDS[token]);
}

type SparseVector = { idx: number[]; w: number[] };

/** Laplace smoothing, as in sklearn's MultinomialNB default. */
const ALPHA = 1.0;

/** Which papers the model trains on and which wait in the queue. Core and
 * included papers count as relevant, excluded as irrelevant; screening
 * labels always carry a state that agrees. */
function labelOf(item: ScreenItem): "relevant" | "irrelevant" | null {
  if (item.screening_label) return item.screening_label;
  if (item.state === "core" || item.state === "included") return "relevant";
  if (item.state === "excluded") return "irrelevant";
  return null;
}

export class ScreeningModel {
  readonly items: ScreenItem[];
  readonly byId = new Map<number, ScreenItem>();
  #vectors = new Map<number, SparseVector>();
  #terms: string[] = [];
  #labels = new Map<number, "relevant" | "irrelevant">();
  /** Work ids that went through the screen, in stream order; core and
   * other priors stay out of the counts and the stopping test. */
  #screened: number[] = [];
  #order: number[] = [];
  /** p(relevant) per work id under the current model, all items. */
  #scores = new Map<number, number>();
  /** Unlabeled candidate ids, best first. */
  #ranked: number[] = [];
  #classSums: [Float64Array, Float64Array] | null = null;
  #classTotals: [number, number] = [0, 0];
  #classCounts: [number, number] = [0, 0];

  constructor(items: ScreenItem[]) {
    this.items = items;
    for (const item of items) this.byId.set(item.work_id, item);
    this.#buildVectors();
    for (const item of items) {
      const label = labelOf(item);
      if (label) this.#labels.set(item.work_id, label);
      if (item.screening_label !== null) this.#screened.push(item.work_id);
    }
    this.#order = items.map((item) => item.work_id);
    this.#retrain();
  }

  /** Papers the screen still owes a decision: candidates, priors
   * excluded. Labeled items drop out (the server cache moves them out of
   * "candidate"; the simulation labels in place). */
  get candidateCount(): number {
    return this.items.filter(
      (item) => item.state === "candidate" && !this.#labels.has(item.work_id),
    ).length;
  }

  /** Screened papers, priors excluded. */
  get labeledCount(): number {
    return this.#screened.length;
  }

  /** Relevant among the screened papers, priors excluded. */
  get relevantFound(): number {
    let count = 0;
    for (const id of this.#screened) if (this.#labels.get(id) === "relevant") count += 1;
    return count;
  }

  /** The current queue: unlabeled candidate ids, best first. */
  rank(): number[] {
    return [...this.#ranked];
  }

  /** p(relevant) under the current model; null before any label exists. */
  scoreOf(workId: number): number | null {
    return this.#labels.size ? (this.#scores.get(workId) ?? null) : null;
  }

  /** Store one decision (or undo it with null) and retrain. */
  setLabel(workId: number, label: "relevant" | "irrelevant" | null): void {
    if (label) {
      this.#labels.set(workId, label);
      if (!this.#screened.includes(workId)) this.#screened.push(workId);
    } else {
      this.#labels.delete(workId);
      this.#screened = this.#screened.filter((id) => id !== workId);
    }
    this.#retrain();
  }

  isLabeled(workId: number): boolean {
    return this.#labels.has(workId);
  }

  #buildVectors(): void {
    const df = new Map<string, number>();
    const counts = new Map<number, Map<string, number>>();
    for (const item of this.items) {
      const tokens = tokenize(`${item.title} ${item.abstract ?? ""}`);
      const bag = new Map<string, number>();
      for (const token of tokens) bag.set(token, (bag.get(token) ?? 0) + 1);
      counts.set(item.work_id, bag);
      for (const token of bag.keys()) df.set(token, (df.get(token) ?? 0) + 1);
    }
    const total = this.items.length;
    const index = new Map<string, number>();
    for (const [token, documentFrequency] of df) {
      index.set(token, this.#terms.length);
      this.#terms.push(token);
      void documentFrequency;
    }
    for (const item of this.items) {
      const bag = counts.get(item.work_id)!;
      const idx: number[] = [];
      const w: number[] = [];
      for (const [token, count] of bag) {
        const j = index.get(token)!;
        const documentFrequency = df.get(token)!;
        const weight = (1 + Math.log(count)) * Math.log(1 + total / documentFrequency);
        idx.push(j);
        w.push(weight);
      }
      const norm = Math.sqrt(w.reduce((sum, weight) => sum + weight * weight, 0));
      if (norm > 0) for (let k = 0; k < w.length; k += 1) w[k] /= norm;
      this.#vectors.set(item.work_id, { idx, w });
    }
  }

  #retrain(): void {
    const vocab = this.#terms.length;
    const sums: [Float64Array, Float64Array] = [new Float64Array(vocab), new Float64Array(vocab)];
    const totals: [number, number] = [0, 0];
    const counts: [number, number] = [0, 0];
    for (const [workId, label] of this.#labels) {
      const c = label === "relevant" ? 0 : 1;
      const vector = this.#vectors.get(workId);
      if (!vector) continue;
      counts[c] += 1;
      for (let k = 0; k < vector.idx.length; k += 1) {
        sums[c][vector.idx[k]] += vector.w[k];
        totals[c] += vector.w[k];
      }
    }
    this.#classSums = counts[0] + counts[1] > 0 ? sums : null;
    this.#classTotals = totals;
    this.#classCounts = counts;

    const n = this.#labels.size;
    this.#scores.clear();
    if (n === 0 || !this.#classSums) {
      this.#ranked = this.#order.filter(
        (id) => !this.#labels.has(id) && this.byId.get(id)?.state === "candidate",
      );
      return;
    }
    // Laplace-smoothed priors keep a class with no examples defined.
    const priorRel = (counts[0] + 1) / (n + 2);
    const priorIrr = (counts[1] + 1) / (n + 2);
    const logPriorRatio = Math.log(priorRel / priorIrr);
    const denominator = [totals[0] + ALPHA * vocab, totals[1] + ALPHA * vocab];
    const scores: { id: number; p: number }[] = [];
    for (const id of this.#order) {
      if (this.#labels.has(id)) continue;
      const vector = this.#vectors.get(id);
      if (!vector) continue;
      let logOdds = logPriorRatio;
      for (let k = 0; k < vector.idx.length; k += 1) {
        const j = vector.idx[k];
        const flpRel = Math.log((this.#classSums[0][j] + ALPHA) / denominator[0]);
        const flpIrr = Math.log((this.#classSums[1][j] + ALPHA) / denominator[1]);
        logOdds += vector.w[k] * (flpRel - flpIrr);
      }
      const p = 1 / (1 + Math.exp(-logOdds));
      this.#scores.set(id, p);
      if (this.byId.get(id)?.state === "candidate") scores.push({ id, p });
    }
    // Labeled items too, so the stopping strata cover the whole set with
    // the same model.
    for (const [workId] of this.#labels) {
      const vector = this.#vectors.get(workId);
      if (!vector) continue;
      let logOdds = logPriorRatio;
      for (let k = 0; k < vector.idx.length; k += 1) {
        const j = vector.idx[k];
        const flpRel = Math.log((this.#classSums[0][j] + ALPHA) / denominator[0]);
        const flpIrr = Math.log((this.#classSums[1][j] + ALPHA) / denominator[1]);
        logOdds += vector.w[k] * (flpRel - flpIrr);
      }
      this.#scores.set(workId, 1 / (1 + Math.exp(-logOdds)));
    }
    // Stable sort: equal scores keep the server's order.
    scores.sort((left, right) => right.p - left.p);
    this.#ranked = scores.map((entry) => entry.id);
  }

  /** Why this card ranks high, from computed facts: the terms that push it
   * toward the relevant class, and how many core papers it cites. */
  reason(workId: number): ScreeningReason {
    const vector = this.#vectors.get(workId);
    if (!vector || !this.#classSums || this.#labels.size === 0) {
      return { matchedTerms: [], citesCore: this.byId.get(workId)?.cited_core ?? 0 };
    }
    const vocab = this.#terms.length;
    const denominator = [
      this.#classTotals[0] + ALPHA * vocab,
      this.#classTotals[1] + ALPHA * vocab,
    ];
    const contributions: { term: string; value: number }[] = [];
    for (let k = 0; k < vector.idx.length; k += 1) {
      const j = vector.idx[k];
      const flpRel = Math.log((this.#classSums[0][j] + ALPHA) / denominator[0]);
      const flpIrr = Math.log((this.#classSums[1][j] + ALPHA) / denominator[1]);
      const value = vector.w[k] * (flpRel - flpIrr);
      if (value > 0) contributions.push({ term: this.#terms[j], value });
    }
    contributions.sort((left, right) => right.value - left.value);
    return {
      matchedTerms: contributions.slice(0, 2).map((entry) => entry.term),
      citesCore: this.byId.get(workId)?.cited_core ?? 0,
    };
  }

  /** Certainty-based stopping, the CMH method of Callaghan & Müller-Hansen
   * (2020): treat prefixes of the screened stream as quasi-random samples,
   * and for each split point test H0 "recall < target" with a
   * hypergeometric tail probability. The smallest p over the splits
   * decides; when it rejects, the number of relevant papers left is below
   * the split's K_target - 1 with confidence 1 - alpha. The stream is the
   * label order (JS Maps iterate in insertion order), and for large
   * streams the split grid steps in strides so the test stays cheap. */
  stopping(options: StoppingOptions = {}): Stopping {
    const target = options.target ?? 0.95;
    const alpha = options.alpha ?? 0.05;
    const found = this.relevantFound;
    // Only the screenable papers count: the priors (core, included,
    // excluded without a label) say nothing about the candidates left.
    const totalDocs = this.labeledCount + this.candidateCount;
    const unseen = totalDocs - this.labeledCount;
    const base: Stopping = {
      found,
      unseen,
      pMin: 1,
      remainingUpper: null,
      recallLower: null,
      target,
      confidence: 1 - alpha,
      canStop: false,
    };
    if (totalDocs === 0) return base;
    if (found === 0 || unseen === 0) {
      // Nothing relevant to lose yet, or everything labeled: recall is
      // settled (1.0) only in the second case.
      return { ...base, canStop: unseen === 0, pMin: unseen === 0 ? 0 : 1 };
    }
    // The screened stream in label order; the server list order stands in
    // for it, as before.
    const stream = this.#screened.map((id) => [id, this.#labels.get(id)] as const);
    const labeled = stream.length;
    const stride = Math.max(1, Math.floor(labeled / 200));
    let pMin = 1;
    let bestKTar = 0;
    for (let i = 1; i < labeled; i += stride) {
      let relevantAmongFirst = 0;
      for (let j = 0; j < i; j += 1) {
        if (stream[j][1] === "relevant") relevantAmongFirst += 1;
      }
      const k = found - relevantAmongFirst;
      const draws = labeled - i;
      const remainingThen = totalDocs - i;
      // Smallest remaining-relevant count compatible with H0 (Eq. 8).
      const kTarget = Math.floor(found / target - relevantAmongFirst + 1);
      const p = hypergeomCdfLower(k, remainingThen, kTarget, draws);
      if (p < pMin) {
        pMin = p;
        bestKTar = kTarget;
      }
    }
    const canStop = pMin < 1 - alpha;
    return {
      ...base,
      pMin,
      remainingUpper: canStop ? bestKTar - 1 : null,
      recallLower: canStop ? found / (found + bestKTar - 1) : null,
      canStop,
    };
  }
}

/** One simulation document: hidden truth plus the text the model sees. */
export type SimDoc = { id: number; text: string; relevant: boolean };

export type SimResult = {
  total: number;
  relevantTotal: number;
  /** Labels the simulation spent, including the two seed labels. */
  labelsUsed: number;
  /** Screened (labeled) count when the stopping rule fired, null if it
   * never did before everything was labeled. */
  screenedAtStop: number | null;
  /** Relevant found at that point; 1.0 means nothing was missed. */
  recallAtStop: number | null;
};

/**
 * ASReview-style simulation over a labeled dataset: seed with one
 * relevant and one irrelevant document, then repeatedly label the
 * top-ranked card with its true class until the stopping rule fires or
 * everything is labeled. Deterministic.
 */
export function simulate(docs: SimDoc[], options: StoppingOptions = {}): SimResult {
  const relevantTotal = docs.filter((doc) => doc.relevant).length;
  const total = docs.length;
  if (total < 2 || relevantTotal === 0) {
    return { total, relevantTotal, labelsUsed: 0, screenedAtStop: null, recallAtStop: null };
  }
  const items: ScreenItem[] = docs.map((doc) => ({
    work_id: doc.id,
    title: doc.text,
    abstract: null,
    year: null,
    venue: null,
    doi: null,
    openalex_id: null,
    state: "candidate",
    screening_label: null,
    note: null,
    cited_core: 0,
  }));
  const model = new ScreeningModel(items);
  const truth = new Map(docs.map((doc) => [doc.id, doc.relevant]));
  const label = (id: number) => model.setLabel(id, truth.get(id) ? "relevant" : "irrelevant");

  const firstRelevant = docs.find((doc) => doc.relevant)!.id;
  const firstIrrelevant = docs.find((doc) => !doc.relevant)!.id;
  label(firstRelevant);
  label(firstIrrelevant);
  let labelsUsed = 2;
  while (true) {
    const stop = model.stopping(options);
    if (stop.canStop) {
      return {
        total,
        relevantTotal,
        labelsUsed,
        screenedAtStop: labelsUsed,
        recallAtStop: stop.found / relevantTotal,
      };
    }
    const next = model.rank()[0];
    if (next === undefined) break;
    label(next);
    labelsUsed += 1;
  }
  return {
    total,
    relevantTotal,
    labelsUsed,
    screenedAtStop: null,
    recallAtStop: model.relevantFound / relevantTotal,
  };
}
