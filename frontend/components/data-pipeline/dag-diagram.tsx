import type { DagBand, SourceKey } from "@/lib/data-pipeline/dag";
import {
  DAG_BANDS,
  DAG_EDGES,
  DAG_STEPS,
  NODE_H,
  NODE_W,
  VIEW_H,
  VIEW_W,
} from "@/lib/data-pipeline/dag";
import { getTranslations } from "next-intl/server";

const DOT_CLASS: Record<SourceKey, string> = {
  openalex: "fill-orange-500 dark:fill-orange-400",
  crossref: "fill-sky-600 dark:fill-sky-400",
  openaire: "fill-teal-600 dark:fill-teal-400",
  pure: "fill-violet-600 dark:fill-violet-400",
  register: "fill-slate-500 dark:fill-slate-400",
  wikidata: "fill-amber-500 dark:fill-amber-400",
  issnPortal: "fill-cyan-600 dark:fill-cyan-400",
  ror: "fill-emerald-600 dark:fill-emerald-400",
  orcid: "fill-green-600 dark:fill-green-400",
  datacite: "fill-rose-600 dark:fill-rose-400",
  zenodo: "fill-indigo-600 dark:fill-indigo-400",
  opencitations: "fill-lime-600 dark:fill-lime-400",
  europepmc: "fill-fuchsia-600 dark:fill-fuchsia-400",
  arxiv: "fill-red-700 dark:fill-red-400",
  rxiv: "fill-pink-600 dark:fill-pink-400",
  db: "",
};

// Service names are proper nouns and stay raw; the two descriptive entries
// come from messages.
const LEGEND: { messageKey?: string; label?: string; className: string; hollow?: boolean }[] = [
  { label: "OpenAlex", className: DOT_CLASS.openalex },
  { label: "Crossref", className: DOT_CLASS.crossref },
  { label: "OpenAIRE", className: DOT_CLASS.openaire },
  { label: "Pure", className: DOT_CLASS.pure },
  { label: "Wikidata", className: DOT_CLASS.wikidata },
  { label: "ISSN portal", className: DOT_CLASS.issnPortal },
  { label: "ROR", className: DOT_CLASS.ror },
  { label: "ORCID", className: DOT_CLASS.orcid },
  { label: "DataCite", className: DOT_CLASS.datacite },
  { label: "Zenodo", className: DOT_CLASS.zenodo },
  { label: "OpenCitations", className: DOT_CLASS.opencitations },
  { label: "Europe PMC", className: DOT_CLASS.europepmc },
  { label: "arXiv", className: DOT_CLASS.arxiv },
  { label: "bioRxiv and medRxiv", className: DOT_CLASS.rxiv },
  { messageKey: "dag.legendRegister", className: DOT_CLASS.register },
  { messageKey: "dag.legendDatabaseOnly", className: "", hollow: true },
];

function SourceDot({ source, cx, cy }: { source: SourceKey; cx: number; cy: number }) {
  if (source === "db") {
    return (
      <circle
        cx={cx}
        cy={cy}
        r={4}
        fill="none"
        strokeWidth={1.2}
        strokeDasharray="2 1.5"
        className="stroke-[var(--muted-foreground)]"
      />
    );
  }
  return <circle cx={cx} cy={cy} r={4} className={DOT_CLASS[source]} />;
}

export async function DagDiagram() {
  const t = await getTranslations("dataPipeline");
  const stepLabels = (band: DagBand) =>
    DAG_STEPS.filter((step) => step.band === band).map((step) => t(`steps.${step.id}`));

  return (
    <div>
      <div className="overflow-x-auto pb-2">
        <svg
          viewBox={`0 0 ${VIEW_W} ${VIEW_H}`}
          className="w-full min-w-[840px]"
          role="img"
          aria-label={t("dag.ariaLabel", {
            global: stepLabels("global").join(", "),
            institution: stepLabels("institution").join(", "),
            final: stepLabels("final").join(", "),
          })}
        >
          <defs>
            <marker
              id="dp-dag-arrow"
              viewBox="0 0 10 10"
              refX="9"
              refY="5"
              markerWidth="7"
              markerHeight="7"
              orient="auto-start-reverse"
            >
              <path d="M 0 0 L 10 5 L 0 10 z" className="fill-[var(--muted-foreground)]" />
            </marker>
          </defs>

          {DAG_BANDS.map((band) => (
            <g key={band.id}>
              <title>{t(`bands.${band.id}`)}</title>
              <rect
                x={band.x}
                y={band.y}
                width={band.w}
                height={band.h}
                rx={8}
                className="fill-[var(--muted)]/80 stroke-[var(--border)]/70"
              />
              <text
                x={band.x + 12}
                y={band.y + 20}
                fontSize={10}
                className="fill-[var(--muted-foreground)] tracking-wide"
              >
                {t(`bands.${band.id}`)}
              </text>
            </g>
          ))}

          {DAG_EDGES.map((edge) => (
            <path
              key={`${edge.from}-${edge.to}`}
              d={edge.d}
              fill="none"
              strokeWidth={1.5}
              opacity={0.7}
              markerEnd="url(#dp-dag-arrow)"
              className="stroke-[var(--muted-foreground)]"
            />
          ))}

          {DAG_STEPS.map((step) => (
            <g key={step.id}>
              <title>{t("dag.nodeTooltip", { label: t(`steps.${step.id}`), job: step.job })}</title>
              <rect
                x={step.x}
                y={step.y}
                width={NODE_W}
                height={NODE_H}
                rx={6}
                className="fill-[var(--card)] stroke-[var(--border)]"
              />
              {step.sources.map((source, i) => (
                <SourceDot
                  key={source}
                  source={source}
                  cx={step.x + 14 + i * 13}
                  cy={step.y + 11}
                />
              ))}
              <text
                x={step.x + 10}
                y={step.y + 27}
                fontSize={12.5}
                className="fill-[var(--foreground)]"
              >
                {t(`steps.${step.id}`)}
              </text>
              <text
                x={step.x + 10}
                y={step.y + 38}
                fontSize={10}
                className="fill-[var(--muted-foreground)]"
              >
                {step.job}
              </text>
            </g>
          ))}
        </svg>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--muted-foreground)]">
        {LEGEND.map((item) => {
          const label = item.messageKey ? t(item.messageKey) : (item.label as string);
          return (
            <span key={label} className="flex items-center gap-1.5">
              <svg width={12} height={12} aria-hidden>
                <circle
                  cx={6}
                  cy={6}
                  r={4}
                  fill={item.hollow ? "none" : undefined}
                  strokeWidth={item.hollow ? 1.2 : undefined}
                  strokeDasharray={item.hollow ? "2 1.5" : undefined}
                  className={item.hollow ? "stroke-[var(--muted-foreground)]" : item.className}
                />
              </svg>
              {label}
            </span>
          );
        })}
      </div>
    </div>
  );
}
