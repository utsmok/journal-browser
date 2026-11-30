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

export const NODE_W = 168;
export const NODE_H = 44;

export const VIEW_W = 1240;
export const VIEW_H = 1880;

export const DAG_BANDS: DagBandRect[] = [
  { id: "global", x: 20, y: 40, w: 1200, h: 440 },
  { id: "institution", x: 20, y: 510, w: 1200, h: 890 },
  { id: "final", x: 20, y: 1420, w: 1200, h: 420 },
];

// Presentation only: source dots and coordinates. Step labels are messages in
// frontend/messages/en/dataPipeline.json under steps.<id>; band labels under
// bands.<id>. Step ids, bands, scripts, and dependencies come from the
// generated plan JSON and are verified against the drawn edges below.
const LAYOUT: Record<string, { sources: SourceKey[]; x: number; y: number; jobSuffix?: string }> = {
  journals: { sources: ["openalex"], x: 40, y: 70 },
  "deals-openaccess-nl": { sources: ["register"], x: 240, y: 70 },
  "deals-jct": { sources: ["register"], x: 440, y: 70 },
  openapc: { sources: ["register"], x: 640, y: 70 },
  "deals-reconcile": { sources: ["db"], x: 840, y: 70 },
  "deals-oaforward": { sources: ["register"], x: 1040, y: 70 },
  publishers: { sources: ["openalex"], x: 40, y: 180 },
  scimagojr: { sources: ["register"], x: 240, y: 180 },
  flags: { sources: ["db"], x: 440, y: 180 },
  doaj: { sources: ["register"], x: 640, y: 180 },
  "oa-colors": { sources: ["openalex"], x: 840, y: 180 },
  "wikidata-journals": { sources: ["wikidata"], x: 1040, y: 180 },
  "deals-issn-l": { sources: ["db"], x: 40, y: 290 },
  "crossref-journals": { sources: ["crossref"], x: 240, y: 290 },
  "publisher-ror": { sources: ["openalex", "ror"], x: 440, y: 290 },
  "ltwa-abbrevs": { sources: ["issnPortal"], x: 640, y: 290 },
  "deals-issn-portal": { sources: ["issnPortal"], x: 40, y: 390 },
  pure: { sources: ["pure"], x: 40, y: 530 },
  "pure-cerif": { sources: ["pure"], x: 40, y: 630, jobSuffix: " --cerif" },
  enrich: { sources: ["openalex", "crossref"], x: 240, y: 630 },
  "pure-entities": { sources: ["pure"], x: 440, y: 630 },
  preprints: { sources: ["arxiv", "rxiv"], x: 640, y: 630 },
  openaire: { sources: ["openaire"], x: 1040, y: 630 },
  "openaire-facts": { sources: ["db"], x: 440, y: 730 },
  stats: { sources: ["openalex"], x: 640, y: 730 },
  reconcile: { sources: ["db"], x: 840, y: 730, jobSuffix: " --institution" },
  "enrich-datacite": { sources: ["datacite"], x: 240, y: 830 },
  "openalex-works": { sources: ["db"], x: 440, y: 830 },
  "pure-authors": { sources: ["db"], x: 440, y: 930 },
  "author-orcid": { sources: ["orcid"], x: 440, y: 1030 },
  "author-ids": { sources: ["openalex"], x: 440, y: 1130 },
  authors: { sources: ["db"], x: 440, y: 1230 },
  "openaire-persons": { sources: ["openaire"], x: 840, y: 1230 },
  "research-outputs": { sources: ["zenodo", "datacite"], x: 440, y: 1330 },
  "work-citations": { sources: ["opencitations"], x: 240, y: 1460 },
  "work-retractions": { sources: ["crossref"], x: 240, y: 1560 },
  "work-fulltext": { sources: ["europepmc"], x: 240, y: 1660 },
  "work-funders": { sources: ["openalex"], x: 640, y: 1460 },
  "funder-awards": { sources: ["openalex"], x: 640, y: 1560 },
  "openalex-funders": { sources: ["openalex"], x: 640, y: 1660 },
  "openaire-funders": { sources: ["openaire"], x: 640, y: 1760 },
  embeddings: { sources: ["db"], x: 1040, y: 1460 },
};

export const DAG_STEPS: DagStep[] = PLAN.steps.map((step) => {
  const lay = LAYOUT[step.id];
  if (!lay) {
    throw new Error(
      `plan step ${step.id} has no layout entry; regenerate or fix lib/data-pipeline/dag.ts`,
    );
  }
  return {
    id: step.id,
    job: step.script + (lay.jobSuffix ?? ""),
    band: step.band,
    sources: lay.sources,
    deps: step.deps,
    x: lay.x,
    y: lay.y,
  };
});

// Hand-routed paths; sources exit right or bottom, targets enter left or top.
// A few long cross-band returns run in dedicated lanes to keep nodes clear.
export const DAG_EDGES: DagEdge[] = [
  // Global band
  { from: "journals", to: "publishers", d: "M 124 114 L 124 180" },
  {
    from: "journals",
    to: "deals-reconcile",
    d: "M 208 72 C 250 56 320 48 400 48 L 800 48 C 860 48 920 54 940 70",
  },
  {
    from: "deals-openaccess-nl",
    to: "deals-reconcile",
    d: "M 324 70 C 350 52 380 42 420 42 L 770 42 C 830 42 866 48 880 70",
  },
  {
    from: "deals-jct",
    to: "deals-reconcile",
    d: "M 608 90 C 640 108 660 128 700 136 L 780 136 C 812 134 832 122 840 108",
  },
  {
    from: "openapc",
    to: "oa-colors",
    d: "M 808 106 C 826 124 842 148 852 164 C 858 174 856 176 856 180",
  },
  { from: "journals", to: "scimagojr", d: "M 176 114 C 196 135 240 152 284 180" },
  { from: "journals", to: "flags", d: "M 208 96 C 300 130 380 150 480 180" },
  { from: "journals", to: "doaj", d: "M 208 90 C 340 124 560 150 684 180" },
  { from: "journals", to: "oa-colors", d: "M 208 84 C 400 122 720 148 880 180" },
  {
    from: "journals",
    to: "ltwa-abbrevs",
    d: "M 208 102 C 280 138 350 172 420 200 C 490 228 550 250 590 262 C 612 270 626 278 640 284 C 654 288 668 289 680 290",
  },
  {
    from: "journals",
    to: "wikidata-journals",
    d: "M 208 78 C 420 98 820 126 990 134 C 1012 136 1024 142 1024 160 L 1024 184 C 1024 190 1030 190 1040 190",
  },
  {
    from: "doaj",
    to: "wikidata-journals",
    d: "M 808 210 C 860 236 930 242 990 232 C 1015 226 1030 216 1040 210",
  },
  {
    from: "journals",
    to: "crossref-journals",
    d: "M 200 114 C 210 124 216 134 216 150 L 216 208 C 216 224 236 230 258 238 C 272 243 280 252 281 268 L 281 290",
  },
  {
    from: "publishers",
    to: "publisher-ror",
    d: "M 124 224 C 124 252 150 272 220 278 L 360 282 C 420 284 456 286 470 290",
  },
  {
    from: "deals-reconcile",
    to: "deals-issn-l",
    d: "M 840 84 C 796 84 784 50 730 50 L 100 50 C 46 50 32 64 32 140 L 32 264 C 32 292 34 304 40 310",
  },
  { from: "deals-issn-l", to: "deals-issn-portal", d: "M 124 334 L 124 390" },
  { from: "deals-issn-l", to: "crossref-journals", d: "M 208 312 L 240 312" },
  // Institution band
  { from: "pure", to: "pure-cerif", d: "M 124 574 L 124 630" },
  { from: "pure", to: "enrich", d: "M 176 574 C 200 594 240 606 284 630" },
  { from: "pure", to: "pure-entities", d: "M 208 545 C 280 570 380 598 470 630" },
  { from: "pure", to: "preprints", d: "M 208 552 C 350 578 520 600 670 622 L 690 630" },
  {
    from: "pure",
    to: "openaire",
    d: "M 208 558 C 400 590 800 614 1010 626 L 1040 630",
  },
  {
    from: "deals-issn-l",
    to: "openaire",
    d: "M 208 410 C 420 452 820 462 1010 470 C 1030 474 1050 482 1058 500 C 1064 520 1066 570 1066 630",
  },
  { from: "enrich", to: "stats", d: "M 348 674 C 460 700 570 712 664 730" },
  { from: "enrich", to: "enrich-datacite", d: "M 300 674 C 300 720 300 790 300 830" },
  {
    from: "pure-entities",
    to: "author-ids",
    d: "M 450 674 C 428 688 422 705 424 730 L 424 1102 C 424 1118 436 1124 460 1130",
  },
  { from: "openaire", to: "openaire-facts", d: "M 1050 674 C 920 712 620 724 470 730" },
  {
    from: "openaire",
    to: "stats",
    d: "M 1208 652 C 1000 660 850 686 780 698 C 754 702 740 708 736 716 L 736 730",
  },
  { from: "openaire-facts", to: "stats", d: "M 608 748 L 640 748" },
  { from: "stats", to: "reconcile", d: "M 808 752 L 840 752" },
  {
    from: "deals-reconcile",
    to: "reconcile",
    d: "M 920 114 C 1000 140 1150 152 1205 160 C 1225 168 1232 180 1232 240 L 1232 690 C 1232 724 1220 744 1190 748 L 1030 750 C 1020 750 1012 750 1008 750",
  },
  {
    from: "scimagojr",
    to: "stats",
    d: "M 280 224 C 252 242 236 258 236 284 L 236 686 C 236 698 350 702 470 704 L 640 706 C 664 708 680 716 684 730",
  },
  {
    from: "flags",
    to: "stats",
    d: "M 460 224 C 445 240 428 252 424 276 L 424 708 C 424 714 460 718 560 719 L 660 720 C 680 721 696 722 700 730",
  },
  {
    from: "openapc",
    to: "stats",
    d: "M 700 114 C 670 136 624 154 616 178 L 616 754 C 616 758 626 762 640 762",
  },
  { from: "stats", to: "openalex-works", d: "M 680 774 C 640 796 560 810 480 822 L 460 830" },
  { from: "openalex-works", to: "pure-authors", d: "M 500 874 L 500 930" },
  {
    from: "openalex-works",
    to: "author-ids",
    d: "M 608 848 C 620 853 624 860 624 872 L 624 1102 C 624 1116 600 1122 580 1124 C 568 1126 560 1127 560 1130",
  },
  {
    from: "pure-cerif",
    to: "pure-authors",
    d: "M 124 674 C 124 720 124 880 124 920 C 124 938 240 944 380 946 C 420 947 436 948 440 950",
  },
  {
    from: "pure-cerif",
    to: "author-ids",
    d: "M 208 656 C 216 660 220 664 220 676 L 220 1140 C 220 1152 300 1154 380 1156 C 420 1157 434 1158 440 1158",
  },
  { from: "pure-authors", to: "author-orcid", d: "M 500 974 L 500 1030" },
  {
    from: "pure-authors",
    to: "author-ids",
    d: "M 608 946 C 620 950 630 954 636 966 L 640 990 L 640 1108 C 640 1120 610 1124 570 1126 C 552 1127 542 1128 540 1130",
  },
  { from: "author-orcid", to: "author-ids", d: "M 500 1074 L 500 1130" },
  {
    from: "author-orcid",
    to: "openaire-persons",
    d: "M 608 1046 C 640 1056 672 1064 680 1082 L 680 1240 C 680 1248 700 1252 740 1253 C 780 1254 820 1254 840 1254",
  },
  { from: "author-ids", to: "authors", d: "M 524 1174 L 524 1230" },
  {
    from: "reconcile",
    to: "authors",
    d: "M 900 774 L 900 1190 C 900 1205 860 1212 780 1215 L 640 1217 C 590 1218 566 1220 560 1230",
  },
  {
    from: "reconcile",
    to: "openaire-persons",
    d: "M 940 774 L 940 1150 C 940 1185 915 1198 885 1203 C 880 1206 880 1215 880 1230",
  },
  { from: "authors", to: "research-outputs", d: "M 524 1274 L 524 1330" },
  // Final band
  {
    from: "stats",
    to: "work-citations",
    d: "M 656 774 L 656 1408 C 656 1422 620 1427 540 1429 L 340 1431 C 296 1432 282 1442 280 1460",
  },
  { from: "work-citations", to: "work-retractions", d: "M 324 1504 L 324 1560" },
  { from: "work-retractions", to: "work-fulltext", d: "M 324 1604 L 324 1660" },
  { from: "stats", to: "work-funders", d: "M 716 774 L 716 1460" },
  { from: "work-funders", to: "funder-awards", d: "M 724 1504 L 724 1560" },
  { from: "funder-awards", to: "openalex-funders", d: "M 724 1604 L 724 1660" },
  { from: "openalex-funders", to: "openaire-funders", d: "M 724 1704 L 724 1760" },
  {
    from: "stats",
    to: "embeddings",
    d: "M 760 774 L 760 1400 C 760 1420 790 1426 850 1428 L 1030 1430 C 1065 1431 1078 1440 1080 1460",
  },
];

// Build-time drift check: the drawn arrows must be exactly the plan's
// dependency pairs, and every layout entry must map to a real plan step.
{
  const planPairs = PLAN.steps
    .flatMap((step) => step.deps.map((dep) => `${dep}->${step.id}`))
    .sort();
  const drawnPairs = DAG_EDGES.map((edge) => `${edge.from}->${edge.to}`).sort();
  const missing = planPairs.filter((pair) => !drawnPairs.includes(pair));
  const extra = drawnPairs.filter((pair) => !planPairs.includes(pair));
  const orphanLayouts = Object.keys(LAYOUT).filter(
    (id) => !PLAN.steps.some((step) => step.id === id),
  );
  const problems = [
    ...missing.map((pair) => `plan edge not drawn: ${pair}`),
    ...extra.map((pair) => `drawn edge not in plan: ${pair}`),
    ...orphanLayouts.map((id) => `layout entry without plan step: ${id}`),
  ];
  if (problems.length > 0) {
    throw new Error(`harvest plan drift detected:\n${problems.join("\n")}`);
  }
}
