/**
 * Screening model for the browser: TF-IDF features built with sklearn's
 * TfidfVectorizer defaults as ASReview configures them, multinomial naive
 * Bayes trained on ASReview's double balance resample (the ASReview
 * default model), certainty-based stopping, and the
 * computed facts behind each card's "why this ranks high" line. Pure
 * TypeScript, no DOM, so the simulation test runs the real model.
 *
 * Ranking is a pure function of the labeled set plus the item texts, so
 * a reload rebuilds the same queue from the server's labels; nothing
 * model-shaped is persisted. After every label the caller calls
 * `setLabel`, and `rank()`/`stopping()` reflect the retrained model.
 */

import { SKLEARN_ENGLISH_STOP_WORDS } from "@/lib/mapper/sklearn-stopwords";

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

/** sklearn's TfidfVectorizer token pattern for stop_words="english":
 * lowercase runs of two or more word characters, with the English stop
 * words dropped after tokenizing. */
export function tokenize(text: string): string[] {
  const matches = text.toLowerCase().match(/[\p{L}\p{N}_]{2,}/gu) ?? [];
  return matches.filter((token) => !SKLEARN_ENGLISH_STOP_WORDS[token]);
}

type SparseVector = { idx: number[]; w: number[] };

/** Laplace/Lidstone smoothing, sklearn MultinomialNB's default. ASReview's
 * NaiveBayesClassifier ships alpha 3.822; on the EvalBench datasets that
 * measured below 1.0 (WSS@95 0.203/0.639 versus 0.233/0.672), so the
 * features are aligned but the classifier keeps 1.0. */
const ALPHA = 1.0;

/** ASReview 1.x default double balance parameters. */
const BALANCE = { a: 2.155, alpha: 0.94, b: 0.789, beta: 1.0 };

/** Seeded mulberry32 PRNG. The balance strategy samples the training
 * set; a fixed seed keeps the ranking a pure function of the labels and
 * texts, as the module docstring promises. */
function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** ASReview's double balance training set: copy the undersampled
 * relevant papers and sample irrelevant ones so both classes carry
 * similar weight. Port of asreview.models.balance.DoubleBalance.sample
 * with its default parameters. Returns work ids, repeats included. */
export function doubleBalance(relIds: number[], irrIds: number[], rng: () => number): number[] {
  const nOne = relIds.length;
  const nZero = irrIds.length;
  if (nOne === 0 || nZero === 0) return [...relIds, ...irrIds];
  const nTrain = nOne + nZero;
  const oneWeight = BALANCE.a * (nOne / nZero) ** -BALANCE.alpha;
  const zeroWeight = 1 - (1 - BALANCE.b) * (1 + Math.log(nTrain)) ** -BALANCE.beta;
  const totalWeight = oneWeight * nOne + zeroWeight * nZero;
  // Number of relevant papers in the training set, randomly rounded.
  const rawOne = (oneWeight * nOne * nTrain) / totalWeight;
  let nOneTrain = Math.floor(rawOne);
  if (rng() < rawOne - nOneTrain) nOneTrain += 1;
  nOneTrain = Math.max(1, Math.min(nTrain - 2, nOneTrain));
  const nZeroTrain = nTrain - nOneTrain;
  const fill = (ids: number[], n: number): number[] => {
    const out: number[] = [];
    for (let copies = Math.floor(n / ids.length); copies > 0; copies -= 1) out.push(...ids);
    const pool = [...ids];
    for (let left = n - out.length; left > 0; left -= 1) {
      out.push(pool.splice(Math.floor(rng() * pool.length), 1)[0]!);
    }
    return out;
  };
  const all = [...fill(relIds, nOneTrain), ...fill(irrIds, nZeroTrain)];
  for (let i = all.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rng() * (i + 1));
    [all[i], all[j]] = [all[j]!, all[i]!];
  }
  return all;
}

/** Which papers the model trains on and which wait in the queue. Core and
 * included papers count as relevant, excluded as irrelevant; screening
 * labels always carry a state that agrees. */
function labelOf(item: ScreenItem): "relevant" | "irrelevant" | null {
  if (item.screening_label) return item.screening_label;
  if (item.state === "core" || item.state === "included") return "relevant";
  if (item.state === "excluded") return "irrelevant";
  return null;
}

/** Minimal paper text fields that determine TF-IDF vectors and corpus identity. */
export type CorpusDocument = Pick<ScreenItem, "work_id" | "title" | "abstract">;

function mixHash32(hash: number, value: number, prime: number): number {
  return Math.imul(hash ^ value, prime) >>> 0;
}

function hashString(h1: number, h2: number, text: string): [number, number] {
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    h1 = mixHash32(h1, code, 0x01000193);
    h2 = mixHash32(h2, code, 0x85ebca6b);
  }
  return [h1, h2];
}

type CachedDocHash = {
  work_id: number;
  title: string;
  abstract: string | null;
  h1: number;
  h2: number;
};

const docHashCache = new WeakMap<CorpusDocument, CachedDocHash>();

function hashDocument(item: CorpusDocument): CachedDocHash {
  const cached = docHashCache.get(item);
  if (
    cached &&
    cached.work_id === item.work_id &&
    cached.title === item.title &&
    cached.abstract === item.abstract
  ) {
    return cached;
  }
  let h1 = 0x811c9dc5;
  let h2 = 0x9e3779b9;
  const idLo = item.work_id >>> 0;
  const idHi = Math.floor(item.work_id / 0x100000000) >>> 0;
  h1 = mixHash32(mixHash32(h1, idLo, 0x01000193), idHi, 0x01000193);
  h2 = mixHash32(mixHash32(h2, idLo, 0x85ebca6b), idHi, 0x85ebca6b);
  [h1, h2] = hashString(h1, h2, item.title);
  // Field separator between title and abstract; distinguish null vs "".
  h1 = mixHash32(h1, item.abstract === null ? 0x1d : 0x1e, 0x01000193);
  h2 = mixHash32(h2, item.abstract === null ? 0x1d : 0x1e, 0x85ebca6b);
  if (item.abstract !== null) {
    [h1, h2] = hashString(h1, h2, item.abstract);
  }
  const entry: CachedDocHash = {
    work_id: item.work_id,
    title: item.title,
    abstract: item.abstract,
    h1,
    h2,
  };
  docHashCache.set(item, entry);
  return entry;
}

/** Deterministic fingerprint of corpus membership, order, and text
 * (`work_id`, `title`, `abstract`). Invariant to screening labels,
 * paper state, notes, and citation counts. */
export function corpusFingerprint(items: readonly CorpusDocument[]): string {
  let h1 = 0x811c9dc5;
  let h2 = 0x9e3779b9;
  for (let i = 0; i < items.length; i += 1) {
    const doc = hashDocument(items[i]);
    h1 = mixHash32(mixHash32(h1, doc.h1, 0x01000193), 0x1f, 0x01000193);
    h2 = mixHash32(mixHash32(h2, doc.h2, 0x85ebca6b), 0x1f, 0x85ebca6b);
  }
  return `${items.length}:${h1.toString(16)}:${h2.toString(16)}`;
}

/** Immutable TF-IDF corpus index built once from paper work IDs, titles,
 * and abstracts. Shared across ScreeningModel instances when only labels
 * or metadata change. */
export class TfidfCorpus {
  #terms: string[] = [];
  #vectors = new Map<number, SparseVector>();
  #fingerprint: string;

  constructor(items: readonly CorpusDocument[]) {
    this.#fingerprint = corpusFingerprint(items);
    this.#buildVectors(items);
  }

  get fingerprint(): string {
    return this.#fingerprint;
  }

  get vocabSize(): number {
    return this.#terms.length;
  }

  get size(): number {
    return this.#vectors.size;
  }

  termAt(index: number): string {
    return this.#terms[index];
  }

  vectorOf(workId: number): SparseVector | undefined {
    return this.#vectors.get(workId);
  }

  #buildVectors(items: readonly CorpusDocument[]): void {
    const df = new Map<string, number>();
    const counts = new Map<number, Map<string, number>>();
    for (const item of items) {
      const tokens = tokenize(`${item.title} ${item.abstract ?? ""}`);
      const bag = new Map<string, number>();
      for (const token of tokens) bag.set(token, (bag.get(token) ?? 0) + 1);
      counts.set(item.work_id, bag);
      for (const token of bag.keys()) df.set(token, (df.get(token) ?? 0) + 1);
    }
    const total = items.length;
    const index = new Map<string, number>();
    for (const [token, documentFrequency] of df) {
      index.set(token, this.#terms.length);
      this.#terms.push(token);
      void documentFrequency;
    }
    for (const item of items) {
      const bag = counts.get(item.work_id)!;
      const idx: number[] = [];
      const w: number[] = [];
      for (const token of bag.keys()) {
        const j = index.get(token)!;
        const documentFrequency = df.get(token)!;
        // sklearn TfidfVectorizer defaults as ASReview configures them:
        // raw term counts, smooth idf ln((1+n)/(1+df)) + 1, l2 norm.
        const idf = Math.log((1 + total) / (1 + documentFrequency)) + 1;
        const weight = bag.get(token)! * idf;
        idx.push(j);
        w.push(weight);
      }
      const norm = Math.sqrt(w.reduce((sum, weight) => sum + weight * weight, 0));
      if (norm > 0) for (let k = 0; k < w.length; k += 1) w[k] /= norm;
      this.#vectors.set(item.work_id, { idx, w });
    }
  }
}

export class ScreeningModel {
  readonly items: ScreenItem[];
  readonly corpus: TfidfCorpus;
  readonly byId = new Map<number, ScreenItem>();
  #labels = new Map<number, "relevant" | "irrelevant">();
  /** Work ids that went through the screen, in stream order; core and
   * other priors stay out of the counts and the stopping test. */
  #screened: number[] = [];
  #order: number[] = [];
  /** p(relevant) per work id under the current model, all items. */
  #scores = new Map<number, number>();
  /** Unlabeled candidate ids, best first. */
  #ranked: number[] = [];
  /** Precomputed per-term log-odds weights (flpRel - flpIrr) for the
   * current trained model; null when no training labels exist. */
  #termLogOdds: Float64Array | null = null;

  constructor(items: ScreenItem[]);
  constructor(corpus: TfidfCorpus, items: ScreenItem[]);
  constructor(itemsOrCorpus: ScreenItem[] | TfidfCorpus, maybeItems?: ScreenItem[]) {
    const items = itemsOrCorpus instanceof TfidfCorpus ? (maybeItems ?? []) : itemsOrCorpus;
    const corpus =
      itemsOrCorpus instanceof TfidfCorpus ? itemsOrCorpus : new TfidfCorpus(itemsOrCorpus);
    this.items = items;
    this.corpus = corpus;
    for (const item of items) this.byId.set(item.work_id, item);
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

  #retrain(): void {
    const vocab = this.corpus.vocabSize;
    const relIds: number[] = [];
    const irrIds: number[] = [];
    for (const [workId, label] of this.#labels) {
      (label === "relevant" ? relIds : irrIds).push(workId);
    }
    // Train on ASReview's double balance resample, so the minority
    // relevant class is not drowned out by a large excluded majority.
    const trainIds = doubleBalance(relIds, irrIds, mulberry32(0x5eed));
    const sums: [Float64Array, Float64Array] = [new Float64Array(vocab), new Float64Array(vocab)];
    const totals: [number, number] = [0, 0];
    const counts: [number, number] = [0, 0];
    for (const workId of trainIds) {
      const c = this.#labels.get(workId) === "relevant" ? 0 : 1;
      const vector = this.corpus.vectorOf(workId);
      if (!vector) continue;
      counts[c] += 1;
      for (let k = 0; k < vector.idx.length; k += 1) {
        sums[c][vector.idx[k]] += vector.w[k];
        totals[c] += vector.w[k];
      }
    }

    const n = trainIds.length;
    this.#scores.clear();
    if (n === 0 || counts[0] + counts[1] === 0) {
      this.#termLogOdds = null;
      this.#ranked = this.#order.filter(
        (id) => !this.#labels.has(id) && this.byId.get(id)?.state === "candidate",
      );
      return;
    }
    // Laplace-smoothed priors keep a class with no examples defined.
    const priorRel = (counts[0] + 1) / (n + 2);
    const priorIrr = (counts[1] + 1) / (n + 2);
    const logPriorRatio = Math.log(priorRel / priorIrr);
    const denomRel = totals[0] + ALPHA * vocab;
    const denomIrr = totals[1] + ALPHA * vocab;
    const termLogOdds = new Float64Array(vocab);
    for (let j = 0; j < vocab; j += 1) {
      const flpRel = Math.log((sums[0][j] + ALPHA) / denomRel);
      const flpIrr = Math.log((sums[1][j] + ALPHA) / denomIrr);
      termLogOdds[j] = flpRel - flpIrr;
    }
    this.#termLogOdds = termLogOdds;

    const scores: { id: number; p: number }[] = [];
    for (const id of this.#order) {
      if (this.#labels.has(id)) continue;
      const vector = this.corpus.vectorOf(id);
      if (!vector) continue;
      let logOdds = logPriorRatio;
      for (let k = 0; k < vector.idx.length; k += 1) {
        logOdds += vector.w[k] * termLogOdds[vector.idx[k]];
      }
      const p = 1 / (1 + Math.exp(-logOdds));
      this.#scores.set(id, p);
      if (this.byId.get(id)?.state === "candidate") scores.push({ id, p });
    }
    // Labeled items too, so the stopping strata cover the whole set with
    // the same model.
    for (const [workId] of this.#labels) {
      const vector = this.corpus.vectorOf(workId);
      if (!vector) continue;
      let logOdds = logPriorRatio;
      for (let k = 0; k < vector.idx.length; k += 1) {
        logOdds += vector.w[k] * termLogOdds[vector.idx[k]];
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
    const vector = this.corpus.vectorOf(workId);
    const termLogOdds = this.#termLogOdds;
    if (!vector || !termLogOdds || this.#labels.size === 0) {
      return { matchedTerms: [], citesCore: this.byId.get(workId)?.cited_core ?? 0 };
    }
    const contributions: { term: string; value: number }[] = [];
    for (let k = 0; k < vector.idx.length; k += 1) {
      const j = vector.idx[k];
      const value = vector.w[k] * termLogOdds[j];
      if (value > 0) contributions.push({ term: this.corpus.termAt(j), value });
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
    const canStop = pMin < alpha;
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
