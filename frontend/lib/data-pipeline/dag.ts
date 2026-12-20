import planJson from "@/lib/data-pipeline-plan.json";

export type DagBand = "global" | "institution" | "final";

export type SourceKey =
  | "openalex"
  | "crossref"
  | "openaire"
  | "pure"
  | "register"
  | "wikidata"
  | "issnPortal"
  | "ror"
  | "orcid"
  | "datacite"
  | "zenodo"
  | "opencitations"
  | "europepmc"
  | "arxiv"
  | "rxiv"
  | "db";

export type DagStep = {
  id: string;
  job: string;
  band: DagBand;
  sources: SourceKey[];
  deps: string[];
  x: number;
  y: number;
};

export type DagBandRect = {
  id: DagBand;
  x: number;
  y: number;
  w: number;
  h: number;
};

export type DagEdge = {
  from: string;
  to: string;
  d: string;
};

export type PlanStep = {
  id: string;
  band: DagBand;
  script: string;
  deps: string[];
};

export const PLAN = planJson as { generatedAt: string; steps: PlanStep[] };

export const NODE_W = 192;
export const NODE_H = 44;

// Presentation only: source dots, and a job suffix where two steps run the
// same script. Step labels are messages in
// frontend/messages/en/dataPipeline.json under steps.<id>; band labels under
// bands.<id>. Step ids, bands, scripts, and dependencies come from the
// generated plan JSON; the layout below places every step and draws every
// dependency from it, so a regenerated plan needs no hand-drawn coordinates.
const PRESENTATION: Record<string, { sources: SourceKey[]; jobSuffix?: string }> = {
  "ecb-rates": { sources: ["register"] },
  journals: { sources: ["openalex"] },
  "deals-openaccess-nl": { sources: ["register"] },
  "deals-jct": { sources: ["register"] },
  "deals-oaforward": { sources: ["register"] },
  jisc: { sources: ["register"] },
  openapc: { sources: ["register"] },
  scimagojr: { sources: ["register"] },
  flags: { sources: ["db"] },
  doaj: { sources: ["register"] },
  opindx: { sources: ["register"] },
  "ltwa-abbrevs": { sources: ["issnPortal"] },
  embeddings: { sources: ["db"], jobSuffix: " --follow" },
  publishers: { sources: ["openalex"] },
  "publisher-ror": { sources: ["openalex", "ror"] },
  "deals-reconcile": { sources: ["db"] },
  "deals-issn-l": { sources: ["db"] },
  "deals-issn-portal": { sources: ["issnPortal"] },
  "oa-colors": { sources: ["db"] },
  "venue-fusion": { sources: ["db"] },
  "jisc-normalize": { sources: ["db"] },
  pure: { sources: ["pure"] },
  "pure-cerif": { sources: ["pure"], jobSuffix: " --cerif" },
  "pure-entities": { sources: ["pure"] },
  "org-edges": { sources: ["db"] },
  enrich: { sources: ["openalex", "crossref"] },
  openaire: { sources: ["openaire"] },
  "openaire-facts": { sources: ["db"] },
  "openaire-enrich": { sources: ["openaire"] },
  stats: { sources: ["openalex"] },
  reconcile: { sources: ["db"] },
  "openalex-works": { sources: ["db"] },
  "pure-authors": { sources: ["db"] },
  "author-ids": { sources: ["openalex"] },
  authors: { sources: ["db"] },
  "author-orcid": { sources: ["orcid"] },
  "openaire-persons": { sources: ["openaire"] },
  "enrich-datacite": { sources: ["datacite"] },
  preprints: { sources: ["arxiv", "rxiv"] },
  "research-outputs": { sources: ["zenodo", "datacite"] },
  "work-funders": { sources: ["openalex"] },
  "funder-awards": { sources: ["openalex"] },
  "openalex-funders": { sources: ["openalex"] },
  "openaire-funders": { sources: ["openaire"] },
  "work-citations": { sources: ["opencitations"] },
  "work-retractions": { sources: ["crossref"] },
  "work-fulltext": { sources: ["europepmc"] },
  "cited-works": { sources: ["openalex"] },
  "work-partners": { sources: ["db"] },
  ror: { sources: ["ror"] },
  scholix: { sources: ["openaire"] },
  "openaire-links": { sources: ["openaire"] },
  "embeddings-refresh": { sources: ["db"] },
  "wikidata-journals": { sources: ["wikidata"] },
  "crossref-journals": { sources: ["crossref"] },
};

// Build-time drift check: every plan step needs a presentation entry, and
// every presentation entry must name a real plan step.
{
  const planIds = new Set(PLAN.steps.map((step) => step.id));
  const problems = [
    ...[...planIds]
      .filter((id) => !(id in PRESENTATION))
      .map((id) => `plan step without presentation entry: ${id}`),
    ...Object.keys(PRESENTATION)
      .filter((id) => !planIds.has(id))
      .map((id) => `presentation entry without plan step: ${id}`),
  ];
  if (problems.length > 0) {
    throw new Error(
      `harvest plan drift detected; fix lib/data-pipeline/dag.ts:\n${problems.join("\n")}`,
    );
  }
}

// Layered layout. Within a band, a step sits one row below its lowest
// same-band dependency; rows wider than COLS wrap. Edges are orthogonal: they
// leave the bottom of a step, run along a track in the gap below its row, and
// enter the top of the target. An edge that skips rows turns into a vertical
// lane between two columns. Tracks and lanes get a slot each, so no two edges
// share a stretch, and gaps grow with the number of slots they hold.
const COLS = 6;
const BAND_ORDER: DagBand[] = ["global", "institution", "final"];
const MARGIN = 20;
const BAND_PAD_TOP = 40;
const BAND_PAD_BOTTOM = 16;
const BAND_GAP = 30;
const SLOT = 8;
const MIN_ROW_GAP = 48;
const MIN_LANE = 40;
const RADIUS = 6;

type Interval = { lo: number; hi: number };

/** Greedy interval colouring: the slot index of each interval, in input order. */
function assignSlots(intervals: Interval[]): { slots: number[]; count: number } {
  const order = intervals.map((_, i) => i).sort((a, b) => intervals[a].lo - intervals[b].lo);
  const slotEnds: number[] = [];
  const slots = new Array<number>(intervals.length);
  for (const i of order) {
    const { lo, hi } = intervals[i];
    let slot = slotEnds.findIndex((end) => end + SLOT <= lo);
    if (slot === -1) {
      slot = slotEnds.length;
      slotEnds.push(hi);
    } else {
      slotEnds[slot] = hi;
    }
    slots[i] = slot;
  }
  return { slots, count: slotEnds.length };
}

/** An SVG path through orthogonal points, with rounded corners. */
function roundedPath(points: [number, number][]): string {
  const pts = points.filter(
    (p, i) => i === 0 || p[0] !== points[i - 1][0] || p[1] !== points[i - 1][1],
  );
  let d = `M ${pts[0][0]} ${pts[0][1]}`;
  for (let i = 1; i < pts.length - 1; i++) {
    const [px, py] = pts[i - 1];
    const [x, y] = pts[i];
    const [nx, ny] = pts[i + 1];
    const r = Math.min(RADIUS, Math.abs(x - px + (y - py)) / 2, Math.abs(nx - x + (ny - y)) / 2);
    const ax = x - Math.sign(x - px) * r;
    const ay = y - Math.sign(y - py) * r;
    const bx = x + Math.sign(nx - x) * r;
    const by = y + Math.sign(ny - y) * r;
    d += ` L ${ax} ${ay} Q ${x} ${y} ${bx} ${by}`;
  }
  const last = pts[pts.length - 1];
  return `${d} L ${last[0]} ${last[1]}`;
}

function layout() {
  const steps = PLAN.steps;
  const byId = new Map(steps.map((step) => [step.id, step]));
  const children = new Map<string, string[]>(steps.map((step) => [step.id, []]));
  for (const step of steps) for (const dep of step.deps) children.get(dep)?.push(step.id);

  // Rank within the band: one below the lowest same-band dependency.
  const rank = new Map<string, number>();
  const rankOf = (id: string): number => {
    const known = rank.get(id);
    if (known !== undefined) return known;
    const step = byId.get(id);
    if (!step) throw new Error(`plan dependency ${id} is not a plan step`);
    const value = Math.max(
      0,
      ...step.deps.filter((dep) => byId.get(dep)?.band === step.band).map((dep) => rankOf(dep) + 1),
    );
    rank.set(id, value);
    return value;
  };

  // Lines: rows of at most COLS steps, in band order then rank order. In a
  // wrapped rank, steps with more dependents go last, nearest to them.
  const lines: { band: DagBand; ids: string[] }[] = [];
  for (const band of BAND_ORDER) {
    const inBand = steps.filter((step) => step.band === band);
    const ranks = Math.max(-1, ...inBand.map((step) => rankOf(step.id))) + 1;
    for (let r = 0; r < ranks; r++) {
      const ids = inBand
        .filter((step) => rankOf(step.id) === r)
        .map((step) => step.id)
        .sort((a, b) => (children.get(a)?.length ?? 0) - (children.get(b)?.length ?? 0));
      for (let i = 0; i < ids.length; i += COLS) {
        lines.push({ band, ids: ids.slice(i, i + COLS) });
      }
    }
  }
  const lineOf = new Map<string, number>();
  lines.forEach((line, i) => {
    for (const id of line.ids) lineOf.set(id, i);
  });

  // Columns: each step goes to the free column nearest the mean column of
  // its dependencies. Steps without placed dependencies use their children
  // from the first pass instead.
  let col = new Map<string, number>();
  const mean = (values: number[]) => values.reduce((a, b) => a + b, 0) / values.length;
  for (let pass = 0; pass < 2; pass++) {
    const prev = col;
    col = new Map();
    for (const line of lines) {
      const wanted = line.ids.map((id) => {
        const deps = (byId.get(id)?.deps ?? []).filter((dep) => col.has(dep));
        if (deps.length > 0) return mean(deps.map((dep) => col.get(dep) ?? 0));
        const kids = (children.get(id) ?? []).filter((kid) => prev.has(kid));
        if (kids.length > 0) return mean(kids.map((kid) => prev.get(kid) ?? 0));
        return (COLS - 1) / 2;
      });
      const order = line.ids.map((_, i) => i).sort((a, b) => wanted[a] - wanted[b]);
      const free = new Set(Array.from({ length: COLS }, (_, c) => c));
      for (const i of order) {
        const want = wanted[i];
        const best = [...free].sort((a, b) => Math.abs(a - want) - Math.abs(b - want) || a - b)[0];
        free.delete(best);
        col.set(line.ids[i], best);
      }
    }
  }

  // Edge routes in grid terms. A lane k runs left of column k (k = COLS is
  // right of the last column); a long edge takes the least used lane among
  // those between its ends.
  type Route = {
    from: string;
    to: string;
    lane: number | null;
    outPort: number;
    inPort: number;
  };
  const routes: Route[] = [];
  const laneUse = new Array<number>(COLS + 1).fill(0);
  for (const step of steps) {
    for (const dep of step.deps) {
      const fromLine = lineOf.get(dep) ?? 0;
      const toLine = lineOf.get(step.id) ?? 0;
      if (toLine <= fromLine) throw new Error(`edge ${dep}->${step.id} does not run downwards`);
      let lane: number | null = null;
      if (toLine > fromLine + 1) {
        const a = col.get(dep) ?? 0;
        const b = col.get(step.id) ?? 0;
        const lo = Math.min(a, b) + (a === b ? 0 : 1);
        const hi = Math.max(a, b) + (a === b ? 1 : 0);
        const candidates = Array.from({ length: hi - lo + 1 }, (_, i) => lo + i);
        const mid = (a + b + 1) / 2;
        lane = candidates.sort(
          (x, y) => laneUse[x] - laneUse[y] || Math.abs(x - mid) - Math.abs(y - mid),
        )[0];
        laneUse[lane]++;
      }
      routes.push({ from: dep, to: step.id, lane, outPort: 0, inPort: 0 });
    }
  }

  // Ports: spread the edges over a step's bottom and top edges, ordered by
  // where the other end (or the lane) lies, so fans do not cross at the node.
  // Entry ports sit half a slot right of the matching exit ports, so an edge
  // entering a step never runs down the same line as one leaving the step
  // above it.
  const towards = (route: Route, end: "from" | "to") =>
    route.lane !== null ? route.lane - 0.5 : (col.get(route[end]) ?? 0);
  for (const step of steps) {
    const out = routes.filter((r) => r.from === step.id);
    out.sort((a, b) => towards(a, "to") - towards(b, "to"));
    out.forEach((r, i) => {
      r.outPort = (i + 1) / (out.length + 1);
    });
    const into = routes.filter((r) => r.to === step.id);
    into.sort((a, b) => towards(a, "from") - towards(b, "from"));
    into.forEach((r, i) => {
      r.inPort = (i + 1) / (into.length + 1) + SLOT / 2 / NODE_W;
    });
  }
  // An edge between two steps in one column whose ports nearly line up
  // runs straight instead of jogging by the half slot.
  for (const r of routes) {
    const sameColumn = r.lane === null && col.get(r.from) === col.get(r.to);
    if (sameColumn && Math.abs(r.inPort - r.outPort) * NODE_W <= SLOT / 2 + 1) r.inPort = r.outPort;
  }

  // Lane widths from their slot counts (slots over the line span they cover).
  const laneIntervals: { route: Route; interval: Interval }[][] = Array.from(
    { length: COLS + 1 },
    () => [],
  );
  for (const route of routes) {
    if (route.lane === null) continue;
    laneIntervals[route.lane].push({
      route,
      interval: {
        lo: (lineOf.get(route.from) ?? 0) * 1000,
        hi: (lineOf.get(route.to) ?? 0) * 1000,
      },
    });
  }
  const laneSlot = new Map<Route, number>();
  const laneSlotCount = laneIntervals.map((entries) => {
    const { slots, count } = assignSlots(entries.map((e) => e.interval));
    entries.forEach((e, i) => {
      laneSlot.set(e.route, slots[i]);
    });
    return count;
  });
  const laneWidth = laneSlotCount.map((count) => Math.max(MIN_LANE, (count + 1) * SLOT));
  const laneX: number[] = [];
  const colX: number[] = [];
  let x = MARGIN;
  for (let c = 0; c <= COLS; c++) {
    laneX.push(x);
    x += laneWidth[c];
    if (c < COLS) {
      colX.push(x);
      x += NODE_W;
    }
  }
  const bandRight = x;
  const portX = (id: string, port: number) => colX[col.get(id) ?? 0] + Math.round(port * NODE_W);
  // Centre each lane's slots in the lane.
  const laneSlotX = (route: Route) => {
    const lane = route.lane ?? 0;
    const used = laneSlotCount[lane];
    return (
      laneX[lane] + (laneWidth[lane] - (used - 1) * SLOT) / 2 + (laneSlot.get(route) ?? 0) * SLOT
    );
  };

  // Horizontal segments per gap (gap g lies below line g).
  type Segment = { route: Route; part: 0 | 1; interval: Interval };
  const gapSegments: Segment[][] = lines.map(() => []);
  for (const route of routes) {
    const fromLine = lineOf.get(route.from) ?? 0;
    const toLine = lineOf.get(route.to) ?? 0;
    const sx = portX(route.from, route.outPort);
    const tx = portX(route.to, route.inPort);
    if (route.lane === null) {
      gapSegments[fromLine].push({
        route,
        part: 0,
        interval: { lo: Math.min(sx, tx), hi: Math.max(sx, tx) },
      });
    } else {
      const lx = laneSlotX(route);
      gapSegments[fromLine].push({
        route,
        part: 0,
        interval: { lo: Math.min(sx, lx), hi: Math.max(sx, lx) },
      });
      gapSegments[toLine - 1].push({
        route,
        part: 1,
        interval: { lo: Math.min(lx, tx), hi: Math.max(lx, tx) },
      });
    }
  }
  const trackSlot = new Map<string, number>();
  const gapTracks = gapSegments.map((segments) => {
    const { slots, count } = assignSlots(segments.map((s) => s.interval));
    segments.forEach((s, i) => {
      trackSlot.set(`${s.route.from}->${s.route.to}:${s.part}`, slots[i]);
    });
    return count;
  });

  // Vertical positions: line tops, and the first track of each gap.
  const lineY: number[] = [];
  const trackTop: number[] = [];
  const bands: DagBandRect[] = [];
  let y = MARGIN;
  lines.forEach((line, i) => {
    const firstInBand = i === 0 || lines[i - 1].band !== line.band;
    if (firstInBand) {
      bands.push({ id: line.band, x: MARGIN, y, w: bandRight - MARGIN, h: 0 });
      y += BAND_PAD_TOP;
    }
    lineY.push(y);
    y += NODE_H;
    const tracksHeight = (gapTracks[i] + 1) * SLOT;
    const lastInBand = i === lines.length - 1 || lines[i + 1].band !== line.band;
    if (lastInBand) {
      trackTop.push(y + SLOT);
      y += Math.max(tracksHeight, BAND_PAD_BOTTOM);
      const band = bands[bands.length - 1];
      band.h = y - band.y;
      y += BAND_GAP;
    } else {
      const gap = Math.max(MIN_ROW_GAP, tracksHeight + SLOT);
      trackTop.push(y + (gap - (gapTracks[i] - 1) * SLOT) / 2);
      y += gap;
    }
  });
  const viewH = y - BAND_GAP + MARGIN;
  const trackY = (route: Route, part: 0 | 1, gap: number) =>
    trackTop[gap] + (trackSlot.get(`${route.from}->${route.to}:${part}`) ?? 0) * SLOT;

  const edges: DagEdge[] = routes.map((route) => {
    const fromLine = lineOf.get(route.from) ?? 0;
    const toLine = lineOf.get(route.to) ?? 0;
    const sx = portX(route.from, route.outPort);
    const tx = portX(route.to, route.inPort);
    const sy = lineY[fromLine] + NODE_H;
    const ty = lineY[toLine];
    const y0 = trackY(route, 0, fromLine);
    if (route.lane === null) {
      return {
        from: route.from,
        to: route.to,
        d: roundedPath([
          [sx, sy],
          [sx, y0],
          [tx, y0],
          [tx, ty],
        ]),
      };
    }
    const lx = laneSlotX(route);
    const y1 = trackY(route, 1, toLine - 1);
    return {
      from: route.from,
      to: route.to,
      d: roundedPath([
        [sx, sy],
        [sx, y0],
        [lx, y0],
        [lx, y1],
        [tx, y1],
        [tx, ty],
      ]),
    };
  });

  const dagSteps: DagStep[] = steps.map((step) => {
    const presentation = PRESENTATION[step.id];
    return {
      id: step.id,
      job: step.script + (presentation.jobSuffix ?? ""),
      band: step.band,
      sources: presentation.sources,
      deps: step.deps,
      x: colX[col.get(step.id) ?? 0],
      y: lineY[lineOf.get(step.id) ?? 0],
    };
  });

  return { steps: dagSteps, edges, bands, viewW: bandRight + MARGIN, viewH };
}

const LAYOUT = layout();

export const VIEW_W = LAYOUT.viewW;
export const VIEW_H = LAYOUT.viewH;
export const DAG_BANDS: DagBandRect[] = LAYOUT.bands;
export const DAG_STEPS: DagStep[] = LAYOUT.steps;
export const DAG_EDGES: DagEdge[] = LAYOUT.edges;
