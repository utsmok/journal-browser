/** Types for the map payload of GET /projects/{id}/map (the `map` field,
 * built by backend services/mapper/mapbuild.py) and the shared panel /
 * cross-view filter state of the map stage. Field names follow the backend
 * emission exactly; labels always come from the data, never from here. */

export type Abstraction = "in silico" | "in vitro" | "ex vivo" | "in vivo" | "clinical";

export type Verdict = "deficit" | "surplus" | "as expected" | "not judged";

export type Calibration = {
  /** Simulated-independence report from gaps.calibrate(). */
  dispersion_size: number | null;
  simulated_matrices: number;
  judged_cells: number;
  false_deficit_rate: number | null;
  false_surplus_rate: number | null;
  rules: {
    min_expected: number;
    deficit_ratio: number;
    surplus_ratio: number;
  };
};

export type ScaleRange = { lo: number; hi: number; n: number };

/** One approach row: harvest totals plus hand-set and measured scales. */
export type Method = {
  id: string;
  label: string;
  short: string;
  abstraction: Abstraction;
  query: string;
  /** Papers of the approach in all of OpenAlex. */
  all_total: number;
  /** Papers of the approach inside the map scope. */
  total: number;
  years: Record<string, number>;
  inst_total: number | null;
  openalex_ids: string[];
  /** Hand-set ranges from the spec: metres and seconds. */
  scale: { length?: [number, number]; time?: [number, number] } | null;
  /** Capability notes from the spec (free-form keys). */
  notes: Record<string, unknown> | null;
  /** Measured log10 SI interquartile ranges from the stored abstracts. */
  measured: { length?: ScaleRange; time?: ScaleRange };
};

export type Target = {
  id: string;
  label: string;
  kind: "device" | "organ";
  query: string;
  total: number;
  years: Record<string, number>;
  inst_total: number | null;
};

export type Cell = {
  m: string;
  t: string;
  total: number;
  /** Home-institution papers in the cell; null when no institution is set. */
  inst: number | null;
  modifier: number | null;
  modifier_inst: number | null;
  years: Record<string, number>;
  top: string[];
  expected: number | null;
  verdict: Verdict | null;
  /** Absolute gap flag: a bench row with fewer than gap_papers papers. */
  gap: boolean;
  key: string;
};

export type ClosestWork = {
  work_id: string;
  openalex_id: string | null;
  doi: string | null;
  title: string;
  year: number | null;
  /** Cross-encoder score against the probe statement; null when unavailable. */
  score: number | null;
};

export type Probe = {
  id: string;
  label: string;
  query: string;
  statement: string;
  total: number;
  top: string[];
  closest: ClosestWork[];
};

export type Cluster = {
  id: number;
  label: string;
  terms: string[];
  /** Cluster centroid in the 0..1 topic projection. */
  x: number;
  y: number;
  n: number;
  inst: number;
  /** Keyword-noise cluster, hidden by default. */
  noise: boolean;
  /** Top three topic names per scheme, from the build. */
  topics?: Record<string, string[]>;
  /** Names at least two schemes support (the consensus row). */
  consensus?: string[];
};

export type Paper = {
  id: string;
  work_id: string;
  doi: string | null;
  title: string;
  year: number | null;
  cites: number;
  venue: string | null;
  authors: string;
  /** Home-institution paper (matched by DOI in the Pure domain). */
  inst: boolean;
  instPeople: string[];
  instGroups: string[];
  topic: string | null;
  abstract: string | null;
  methods: string[];
  targets: string[];
  probes: string[];
  /** Ids of papers in the map that this paper cites. */
  refs: string[];
  x: number;
  y: number;
  cluster: number;
};

export type Quote = { quote: string; url: string; score: number | null };

export type InstPerson = { id: string; name: string; groups: string[]; papers: string[] };

export type InstPartner = {
  ror: string;
  name: string;
  country: string;
  orgType: string;
  count: number;
  papers: string[];
};

export type InstFunder = {
  openalexId: string | null;
  name: string;
  count: number;
  papers: string[];
};

export type InstJournal = {
  issnL: string;
  title: string;
  publisher: string;
  quartile: string | null;
  count: number;
  papers: string[];
};

export type MapData = {
  generated: string | null;
  generated_from: {
    project_id: string;
    project_name: string;
    spec_hash: string | null;
    spec_changed: boolean;
  };
  meta: {
    brief: string | null;
    institution: string | null;
    scope: string | null;
    modifier: string | null;
    calibration: Calibration;
    noiseSimilarity: number;
    skippedNoise: number;
  };
  methods: Method[];
  targets: Target[];
  cells: Cell[];
  probes: Probe[];
  clusters: Cluster[];
  papers: Paper[];
  quotes: Quote[];
  institution: {
    name: string | null;
    code: string | null;
    people: InstPerson[];
    partners: InstPartner[];
    funders: InstFunder[];
    journals: InstJournal[];
  };
};

/** Per-cell view state the stage stores via PUT map/overrides. */
export type CellOverride = { dismissed?: boolean; note?: string };
export type Overrides = Record<string, CellOverride>;

export type LitFilter = {
  methodId?: string;
  targetId?: string;
  onlyInst?: boolean;
  selectedPaperId?: string;
  label?: string;
};

/** What the shared panel shows: a list of papers (matrix cell, probe,
 * institution group) or one paper with its citation links in the map. */
export type PanelState =
  | {
      mode: "papers";
      title: string;
      note?: string;
      counts?: string;
      openalexUrl?: string;
      filterHint?: LitFilter;
      cellKey?: string;
      papers: Paper[];
    }
  | { mode: "paper"; paper: Paper; cites: Paper[]; citedBy: Paper[] };
