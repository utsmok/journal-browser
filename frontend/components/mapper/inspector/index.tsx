"use client";

/**
 * Inspector: the record of the selected paper (per-source field values,
 * citation counts per source, topics per scheme, provenance, OpenAIRE
 * projects, state buttons), the explorer score parts of a selected
 * candidate, and the vocabulary term or query clause detail the client
 * already holds.
 */
import Link from "next/link";
import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { InfoTip } from "@/components/ui/hint";
import { useProject } from "@/components/mapper/workspace/project-context";
import {
  ApiError,
  mapperGet,
  mapperPost,
  mapperPut,
  type MapperWork,
  type MapperWorkLinks,
} from "@/lib/mapper/api";
import { confidenceLine } from "@/lib/mapper/holdings";
import { boostCount, explorerBoosts, scoreCandidates } from "@/lib/mapper/scoring";
import { readTree } from "@/lib/mapper/query-tree";
import { readVocabulary } from "@/lib/mapper/vocabulary";
import { TOPIC_SCHEME_LABELS, type ChecksOut } from "@/lib/mapper/vocabulary-api";
import type { TermCount } from "@/lib/mapper/query-api";
import type { components } from "@/lib/api-types";

type ProjectState = components["schemas"]["PaperOut"]["state"];
type SideBySideOut = components["schemas"]["SideBySideOut"];
type OpenaireProjectsOut = components["schemas"]["OpenaireProjectsOut"];
type ExplorerOut = components["schemas"]["ExplorerOut"];

/** Topic row from the side-by-side endpoint or the work record. */
type TopicRow = Record<string, unknown>;
type TopicGroup = { members: TopicRow[] };

const text = (value: unknown): string => (typeof value === "string" ? value : "");
const yesNo = (value: unknown): string => (value === true ? "yes" : value === false ? "no" : "—");

/** JSON payloads of the mapper API reach this module as loosely typed
 * dicts; one guard keeps the field reads checked. */
function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

function topicRows(value: unknown): TopicRow[] {
  return Array.isArray(value) ? value : [];
}

function groupOf(group: unknown): TopicGroup {
  return { members: topicRows(asRecord(group)["members"]) };
}

/** The work's topics grouped by scheme, when the side-by-side endpoint
 * has no crosswalk data for this project. */
function groupsByScheme(rows: TopicRow[]): TopicGroup[] {
  const byScheme = new Map<string, TopicRow[]>();
  for (const topic of rows) {
    const scheme = text(topic["scheme"]) || "unknown";
    const members = byScheme.get(scheme) ?? [];
    members.push(topic);
    byScheme.set(scheme, members);
  }
  return [...byScheme.values()].map((members) => ({ members }));
}

function topicChip(topic: TopicRow): string {
  const scheme = text(topic["scheme"]);
  const name = text(topic["name"]);
  const label = TOPIC_SCHEME_LABELS[scheme] ?? scheme;
  return label && name ? `${label}: ${name}` : name || label || "unknown";
}

function topicMethod(topic: TopicRow): string {
  const method = text(topic["group_method"]);
  return method && method !== "exact" ? method : "";
}

function authorName(author: unknown): string {
  const record = asRecord(author);
  const name = text(record["name"]);
  if (name) return name;
  return [text(record["given"]), text(record["family"])].filter(Boolean).join(" ");
}

export default function Inspector() {
  const { selected } = useProject();

  if (!selected) {
    return (
      <p className="text-sm text-[var(--muted-foreground)]">
        Nothing selected. Pick a paper in a stage table or the network graph.
      </p>
    );
  }
  if (selected.kind === "term") {
    return <TermInspector termId={selected.id} />;
  }
  if (selected.kind === "clause") {
    return <ClauseInspector clauseId={selected.id} />;
  }
  return <PaperInspector workId={Number(selected.id)} />;
}

/** Cache keys the stages write so the inspector can show the latest
 * results without its own API calls. */
export const VOCAB_CHECKS_KEY = (projectId: string) =>
  ["mapper", "project", projectId, "vocab-checks"] as const;
export const TERM_COUNTS_KEY = (projectId: string) =>
  ["mapper", "project", projectId, "term-counts"] as const;

const MATCH_LABEL = { phrase: "exact phrase", stem: "stemmed" } as const;

/** The vocabulary concept holding `termId`, or null. Used by the term
 * inspector; no fetches, the stages own that data. */
function findVocabTerm(raw: unknown, termId: string): { conceptName: string; text: string } | null {
  const vocab = readVocabulary(raw);
  for (const concept of vocab.concepts) {
    const term = concept.terms.find((t) => t.id === termId);
    if (term) return { conceptName: concept.name || "Unnamed concept", text: term.text };
  }
  return null;
}

/** The query block holding `termId`, or null. */
function findTreeTerm(
  raw: unknown,
  termId: string,
): { block: string; text: string; mode: "phrase" | "stem"; enabled: boolean } | null {
  const tree = readTree(raw);
  for (const concept of tree.concepts) {
    const term = concept.terms.find((t) => t.id === termId);
    if (term) {
      return {
        block: concept.label || "Unnamed block",
        text: term.text,
        mode: term.mode,
        enabled: term.enabled,
      };
    }
  }
  return null;
}

/** The selected vocabulary or query term: concept, match mode, and the
 * latest term-check flags or core coverage a stage has computed. No
 * fetches; the stages own that data. */
function TermInspector({ termId }: { termId: string }) {
  const { project } = useProject();
  const projectId = project.id;

  const vocabHit = findVocabTerm(project.vocabulary, termId);
  const treeHit = findTreeTerm(project.query_tree, termId);

  // Latest term-check run of the vocabulary stage, if it ran.
  const checksQuery = useQuery<ChecksOut | null>({
    queryKey: VOCAB_CHECKS_KEY(projectId),
    queryFn: async () => null,
    enabled: false,
  });
  // Latest per-term counts of the query stage, if they ran.
  const countsQuery = useQuery<TermCount[]>({
    queryKey: TERM_COUNTS_KEY(projectId),
    queryFn: async () => [],
    enabled: false,
  });

  const termText = treeHit?.text ?? vocabHit?.text ?? null;
  const checkRow = React.useMemo(() => {
    if (!termText) return null;
    const rows = checksQuery.data?.results ?? [];
    return (
      rows.find(
        (row) => row.term === termText && (!vocabHit || row.concept === vocabHit.conceptName),
      ) ??
      rows.find((row) => row.term === termText) ??
      null
    );
  }, [checksQuery.data, termText, vocabHit]);
  const termCount = React.useMemo(
    () => countsQuery.data?.find((row) => row.id === termId) ?? null,
    [countsQuery.data, termId],
  );

  if (!vocabHit && !treeHit) {
    return (
      <p className="text-sm text-[var(--muted-foreground)]">
        This term is no longer in the vocabulary or the query.
      </p>
    );
  }

  const flags = checkRow
    ? (
        [
          ["Stem drift", checkRow.stem_drift.flagged],
          ["Under-match", checkRow.under_match.flagged],
          ["Topic drift", checkRow.topic_drift.flagged],
          ["Unique yield", checkRow.unique_yield.flagged],
        ] as const
      )
        .filter(([, flagged]) => flagged)
        .map(([name]) => name)
    : [];

  return (
    <div className="space-y-3 text-sm">
      <div>
        <h3 className="font-semibold break-words">{termText}</h3>
        <p className="mt-1 text-[var(--muted-foreground)]">
          {vocabHit ? `Concept: ${vocabHit.conceptName}` : `Query block: ${treeHit?.block ?? "—"}`}
        </p>
        {treeHit && (
          <p className="mt-0.5 text-[var(--muted-foreground)]">
            Match mode: {MATCH_LABEL[treeHit.mode]}
            {treeHit.enabled ? "" : ", term off"}
          </p>
        )}
      </div>

      {termCount && (
        <section aria-label="Core coverage">
          <h4 className="font-medium">Core coverage</h4>
          <p className="mt-1 text-[var(--muted-foreground)]">
            Finds {termCount.count.toLocaleString()} works, {termCount.core.toLocaleString()} of
            them core papers.
          </p>
        </section>
      )}

      <section aria-label="Term checks">
        <h4 className="font-medium">Term checks</h4>
        {checksQuery.data == null ? (
          <p className="mt-1 text-[var(--muted-foreground)]">
            Not checked yet; run the term checks in the vocabulary stage.
          </p>
        ) : flags.length === 0 ? (
          <p className="mt-1 text-[var(--muted-foreground)]">No flags in the last run.</p>
        ) : (
          <p className="mt-1 text-[var(--muted-foreground)]">
            Flagged in the last run: {flags.join(", ")}.
          </p>
        )}
      </section>
    </div>
  );
}

/** The selected query clause: the block and its terms as the query
 * stage holds them. */
function ClauseInspector({ clauseId }: { clauseId: string }) {
  const { project } = useProject();

  const clause = React.useMemo(() => {
    const tree = readTree(project.query_tree);
    return tree.concepts.find((concept) => concept.id === clauseId) ?? null;
  }, [project.query_tree, clauseId]);

  if (!clause) {
    return (
      <p className="text-sm text-[var(--muted-foreground)]">
        This clause is no longer in the query.
      </p>
    );
  }

  return (
    <div className="space-y-3 text-sm">
      <div>
        <h3 className="font-semibold">{clause.label || "Unnamed clause"}</h3>
        <p className="mt-1 text-[var(--muted-foreground)]">
          {clause.enabled
            ? "In the query; its terms are combined with OR."
            : "Off; not part of the query."}
        </p>
      </div>
      <section aria-label="Terms of this clause">
        <h4 className="font-medium">Terms</h4>
        <ul className="mt-1 space-y-1">
          {clause.terms.map((term) => (
            <li key={term.id} className={term.enabled ? "" : "text-[var(--muted-foreground)]"}>
              {term.text || "(empty)"}
              <span className="ml-1 text-xs text-[var(--muted-foreground)]">
                {MATCH_LABEL[term.mode]}
                {term.enabled ? "" : ", off"}
              </span>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function PaperInspector({ workId }: { workId: number }) {
  const { project, papers, select } = useProject();
  const projectId = project.id;
  const queryClient = useQueryClient();

  const workQuery = useQuery({
    queryKey: ["mapper", "work", workId],
    queryFn: ({ signal }) => mapperGet<MapperWork>(`/works/${workId}`, undefined, signal),
  });

  const paper = papers.find((p) => p.work_id === workId);
  const titleById = React.useMemo(() => {
    const map = new Map<number, string>();
    for (const row of papers) map.set(row.work_id, row.work.title);
    return map;
  }, [papers]);

  const topicsQuery = useQuery({
    queryKey: ["mapper", "project", projectId, "topics", workId],
    queryFn: ({ signal }) =>
      mapperGet<SideBySideOut>(
        `/projects/${projectId}/topics/side-by-side`,
        { work_id: workId },
        signal,
      ),
    enabled: workQuery.isSuccess,
  });

  const openaireQuery = useQuery({
    queryKey: ["mapper", "project", projectId, "openaire", workId],
    queryFn: ({ signal }) =>
      mapperGet<OpenaireProjectsOut>(
        `/projects/${projectId}/openaire/projects`,
        { work_id: workId },
        signal,
      ),
    enabled: workQuery.isSuccess,
  });

  // Merged citation links ("found by N sources") and the version group
  // of this work; cheap local reads over stored edge rows.
  const linksQuery = useQuery({
    queryKey: ["mapper", "work", workId, "links"],
    queryFn: ({ signal }) =>
      mapperGet<MapperWorkLinks>(`/works/${workId}/links`, undefined, signal),
    enabled: workQuery.isSuccess,
  });

  const enrich = useMutation({
    mutationFn: () => mapperPost(`/works/${workId}/enrich`),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["mapper", "work", workId] });
    },
  });

  // Explorer data lives in the cache the explore stage fills; a paper
  // selected there gets its score parts here. Never fetched from this
  // component, so other stages pay nothing.
  const exploreQuery = useQuery({
    queryKey: ["mapper", "project", projectId, "explore"],
    queryFn: ({ signal }) =>
      mapperGet<ExplorerOut>(`/projects/${projectId}/explore`, undefined, signal),
    enabled: false,
  });
  const explore = exploreQuery.data;
  const boosts = React.useMemo(() => explorerBoosts(project.query_tree), [project.query_tree]);
  const candidate = React.useMemo(() => {
    if (!explore) return null;
    return (
      scoreCandidates(explore.candidates, boosts, new Date().getFullYear()).find(
        (row) => row.work_id === workId,
      ) ?? null
    );
  }, [explore, boosts, workId]);

  const refresh = React.useCallback(() => {
    void queryClient.invalidateQueries({
      queryKey: ["mapper", "project", projectId, "papers"],
    });
    void queryClient.invalidateQueries({
      queryKey: ["mapper", "project", projectId, "explore"],
    });
  }, [projectId, queryClient]);

  const setState = useMutation({
    mutationFn: (state: ProjectState) =>
      mapperPut(`/projects/${projectId}/papers/${workId}`, { state }),
    onSuccess: refresh,
  });

  if (workQuery.isPending) {
    return <p className="text-sm text-[var(--muted-foreground)]">…</p>;
  }
  if (workQuery.isError) {
    return (
      <p className="text-sm text-[var(--destructive)]">
        {workQuery.error instanceof ApiError && workQuery.error.status === 404
          ? "This paper is no longer in the project."
          : "The record could not be loaded."}
      </p>
    );
  }
  const work = workQuery.data;

  const sources = Object.keys(work.per_source ?? {});
  const perSource = new Map(
    sources.map((source) => [source, asRecord(asRecord(work.per_source)[source])]),
  );
  const citedBy = asRecord(work.cited_by);
  const openalexCount = typeof citedBy["openalex"] === "number" ? citedBy["openalex"] : null;
  const higherSource = Object.entries(citedBy)
    .filter(
      ([source, count]) =>
        source !== "openalex" &&
        typeof count === "number" &&
        openalexCount != null &&
        count > openalexCount,
    )
    .sort((a, b) => (b[1] as number) - (a[1] as number))[0];

  const groups: TopicGroup[] = topicsQuery.data
    ? topicRows(topicsQuery.data.groups).map(groupOf)
    : groupsByScheme(topicRows(work.topics));

  const authorLine = work.authors.slice(0, 6).map(authorName).filter(Boolean).join(", ");
  const moreAuthors = work.authors.length > 6 ? ` and ${work.authors.length - 6} more` : "";

  const stateButtons = (
    [
      { state: "core", label: "Core" },
      { state: "included", label: "Include" },
      { state: "excluded", label: "Exclude" },
    ] as { state: ProjectState; label: string }[]
  ).filter((button) => button.state !== paper?.state);

  const openaire = openaireQuery.data;
  const noProject =
    (openaire?.missing ?? []).includes(workId) || (openaire?.projects.length ?? 0) === 0;

  return (
    <div className="space-y-4 text-sm">
      <div>
        <h3 className="font-semibold leading-snug">{work.title}</h3>
        <p className="mt-1 text-[var(--muted-foreground)]">
          {[work.year, work.venue, work.type].filter(Boolean).join(" · ") || "No record details"}
        </p>
        {authorLine && (
          <p className="mt-1 text-[var(--muted-foreground)]">
            {authorLine}
            {moreAuthors}
          </p>
        )}
        <div className="mt-1 flex flex-wrap items-center gap-1">
          {work.is_retracted && <Badge variant="destructive">Retracted</Badge>}
          {work.doi && (
            <Link
              href={`https://doi.org/${work.doi}`}
              className="text-xs underline underline-offset-2"
            >
              DOI
            </Link>
          )}
          {work.openalex_id && (
            <Link
              href={`https://openalex.org/${work.openalex_id}`}
              className="text-xs underline underline-offset-2"
            >
              OpenAlex
            </Link>
          )}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        {stateButtons.map((button) => (
          <Button
            key={button.state}
            variant="outline"
            size="sm"
            disabled={setState.isPending}
            onClick={() => setState.mutate(button.state)}
          >
            {button.label}
          </Button>
        ))}
        <span className="text-xs text-[var(--muted-foreground)]">
          now: {paper?.state ?? "not in project"}
        </span>
      </div>

      {candidate && explore && (
        <section aria-label="Explorer scores">
          <h4 className="font-medium">Why it is suggested</h4>
          <ul className="mt-1 space-y-0.5 text-[var(--muted-foreground)]">
            <li>
              Cited by {candidate.features.in_links} selection papers, cites{" "}
              {candidate.features.out_links}.
            </li>
            {boostCount(candidate.title, boosts) > 0 && (
              <li>
                {boostCount(candidate.title, boosts)} query terms match the title, which boosts the
                link score.
              </li>
            )}
            <li>Links {candidate.scores.linkCount.toFixed(1)}</li>
            <li>Co-citation {candidate.scores.cocitation.toFixed(2)}</li>
            <li>Coupling {candidate.scores.coupling.toFixed(2)}</li>
            {candidate.scores.similarity != null && (
              <li>Similarity {candidate.scores.similarity.toFixed(2)}</li>
            )}
            {candidate.scores.combined != null && (
              <li>Combined rank {candidate.scores.combined.toFixed(2)} (lower is better)</li>
            )}
          </ul>
          {candidate.connections.length > 0 && (
            <>
              <h4 className="mt-3 font-medium">Selection papers it connects to</h4>
              <ul className="mt-1 space-y-0.5">
                {candidate.connections.map((conn) => {
                  const sel = explore.selection.find((row) => row.work_id === conn.work_id);
                  const direction =
                    conn.cites && conn.cited_by
                      ? "cites and is cited by"
                      : conn.cites
                        ? "cites"
                        : "is cited by";
                  const edge = (linksQuery.data?.edges ?? []).find(
                    (e) =>
                      (e.citing === conn.work_id && e.cited === workId) ||
                      (e.cited === conn.work_id && e.citing === workId),
                  );
                  const confidence = confidenceLine(edge?.sources ?? conn.sources);
                  return (
                    <li key={conn.work_id}>
                      {direction} &ldquo;{sel?.title ?? `work #${conn.work_id}`}&rdquo;
                      {confidence && (
                        <span className="text-[var(--muted-foreground)]"> ({confidence})</span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </>
          )}
        </section>
      )}

      {work.abstract && (
        <details>
          <summary className="cursor-pointer font-medium">Abstract</summary>
          <p className="mt-1 leading-relaxed text-[var(--muted-foreground)]">{work.abstract}</p>
        </details>
      )}

      <section aria-label="Values per source">
        <h4 className="font-medium">Per source</h4>
        {sources.length === 0 ? (
          <p className="text-[var(--muted-foreground)]">No per-source records stored.</p>
        ) : (
          <ul className="mt-1 space-y-2">
            {sources.map((source) => {
              const row = perSource.get(source) ?? {};
              const fields = [
                `abstract ${yesNo(row["abstract"])}`,
                `type ${text(row["type"]) || "—"}`,
                `language ${text(row["language"]) || "—"}`,
                `cited by ${typeof row["cited_by"] === "number" ? String(row["cited_by"]) : "—"}`,
                `retracted ${yesNo(row["retracted"])}`,
                `license ${text(row["license"]) || "—"}`,
              ];
              if (typeof row["fwci"] === "number") fields.push(`fwci ${row["fwci"]}`);
              if (typeof row["percentile"] === "number") {
                fields.push(`percentile ${Math.round(row["percentile"] * 100)}`);
              }
              if (typeof row["rcr"] === "number") fields.push(`RCR ${row["rcr"]}`);
              if (typeof row["nih_percentile"] === "number") {
                fields.push(`NIH percentile ${row["nih_percentile"]}`);
              }
              if (Array.isArray(row["related"]) && row["related"].length > 0) {
                fields.push(`${row["related"].length} related ids`);
              }
              return (
                <li key={source} className="text-xs">
                  <span className="font-medium">{source}</span>
                  <p className="mt-0.5 text-[var(--muted-foreground)]">{fields.join(" · ")}</p>
                </li>
              );
            })}
          </ul>
        )}
        {higherSource && openalexCount != null && (
          <p className="mt-1 text-xs text-[var(--muted-foreground)]">
            {higherSource[0]} counts {String(higherSource[1])} citations; OpenAlex counts{" "}
            {openalexCount}.
          </p>
        )}
        <div className="mt-2">
          <Button
            variant="outline"
            size="sm"
            disabled={enrich.isPending}
            onClick={() => enrich.mutate()}
          >
            Fetch citation impact
          </Button>
          <InfoTip
            label="Citation impact"
            content="Asks iCite for the relative citation ratio (PubMed papers) and DataCite for related identifiers. Both are free and need no key; fwci and the citation percentile already ride in the OpenAlex record."
            className="ml-1 align-middle"
          />
          {enrich.isError && (
            <p className="mt-1 text-xs text-[var(--destructive)]">The enrichment lookup failed.</p>
          )}
        </div>
      </section>

      <VersionsBlock
        versions={linksQuery.data?.versions ?? []}
        onSelect={(id) => select({ kind: "paper", id: String(id) })}
      />

      <section aria-label="Topics">
        <h4 className="font-medium">Topics</h4>
        {groups.length === 0 ? (
          <p className="text-[var(--muted-foreground)]">No topics stored.</p>
        ) : (
          <ul className="mt-1 space-y-2">
            {groups.map((group, groupIndex) => (
              <li key={groupIndex} className="flex flex-wrap items-center gap-1">
                {group.members.map((topic, index) => {
                  const method = topicMethod(topic);
                  return (
                    <React.Fragment key={`${groupIndex}-${index}`}>
                      {index > 0 && <span className="text-[var(--muted-foreground)]">=</span>}
                      <span className="rounded-[var(--radius)] bg-[var(--muted)] px-1.5 py-0.5 text-xs">
                        {topicChip(topic)}
                        {method && (
                          <span className="ml-1 text-[var(--muted-foreground)]">({method})</span>
                        )}
                      </span>
                    </React.Fragment>
                  );
                })}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-label="Provenance">
        <h4 className="font-medium">How it was found</h4>
        {!paper || paper.provenance.length === 0 ? (
          <p className="text-[var(--muted-foreground)]">No provenance recorded.</p>
        ) : (
          <ul className="mt-1 list-disc pl-5 text-[var(--muted-foreground)]">
            {paper.provenance.map((entry, index) => (
              <li key={index}>{provenanceLine(entry, titleById)}</li>
            ))}
          </ul>
        )}
      </section>

      <section aria-label="Funded projects">
        <h4 className="font-medium">Funding (OpenAIRE)</h4>
        {openaireQuery.isPending ? (
          <p className="text-[var(--muted-foreground)]">…</p>
        ) : openaireQuery.isError ? (
          <p className="text-[var(--muted-foreground)]">The funding lookup failed.</p>
        ) : noProject ? (
          <p className="text-[var(--muted-foreground)]">No project found.</p>
        ) : (
          <ul className="mt-1 space-y-0.5">
            {openaire?.projects.map((projectRow) => (
              <li key={projectRow.id}>
                {[projectRow.funder, projectRow.acronym || projectRow.code, projectRow.title]
                  .filter(Boolean)
                  .join(" — ")}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

/** The version groups of the selected work: preprint and version of
 * record stay separate works; this lists each group's members. */
function VersionsBlock({
  versions,
  onSelect,
}: {
  versions: MapperWorkLinks["versions"];
  onSelect: (workId: number) => void;
}) {
  if (versions.length === 0) return null;
  return (
    <section aria-label="Versions">
      <h4 className="font-medium">Versions</h4>
      <ul className="mt-1 space-y-1">
        {versions.map((group) => (
          <li key={group.members.map((member) => member.work_id).join("-")}>
            <ul className="space-y-0.5 text-[var(--muted-foreground)]">
              {group.members.map((member) => (
                <li key={member.work_id}>
                  <button
                    type="button"
                    onClick={() => onSelect(member.work_id)}
                    className="text-left hover:text-[var(--primary-text)] hover:underline"
                  >
                    {member.primary ? "Version of record: " : "Other version: "}
                    {member.title}
                  </button>
                  <span className="ml-1 text-xs">
                    {[member.year, member.type].filter(Boolean).join(" · ")}
                  </span>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
}

function provenanceLine(entry: Record<string, unknown>, titleById: Map<number, string>): string {
  const via = text(entry["via"]);
  const round = typeof entry["round"] === "number" ? entry["round"] : null;
  const source = text(entry["source"]);
  const clause = text(entry["clause"]);
  const direction = text(entry["direction"]);
  const fromId = typeof entry["from_work_id"] === "number" ? entry["from_work_id"] : null;
  const fromTitle = fromId != null ? titleById.get(fromId) : undefined;

  if (via === "seed") return "added as a seed";
  if (via === "expansion") {
    const owner = fromTitle
      ? `"${fromTitle}"`
      : fromId != null
        ? `work #${fromId}`
        : "the selection";
    return [
      `found in round ${round ?? "?"}`,
      `${direction || "linked"} of ${owner}`,
      source ? `by ${source}` : "",
    ]
      .filter(Boolean)
      .join(", ");
  }
  if (via === "clause" || clause) return `found by the query clause "${clause}"`;
  return `found (${via || "origin unknown"})`;
}
