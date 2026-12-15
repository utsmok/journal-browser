"use client";

/**
 * Inspector: the record of the selected paper (per-source field values,
 * citation counts per source, topics per scheme, provenance, OpenAIRE
 * projects, state buttons), plus a short line for term and clause
 * selections, whose detail belongs to their own stages.
 */
import Link from "next/link";
import * as React from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useProject } from "@/components/mapper/workspace/project-context";
import { ApiError, mapperGet, mapperPut, type MapperWork } from "@/lib/mapper/api";
import type { components } from "@/lib/api-types";

type ProjectState = components["schemas"]["PaperOut"]["state"];
type SideBySideOut = components["schemas"]["SideBySideOut"];
type OpenaireProjectsOut = components["schemas"]["OpenaireProjectsOut"];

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
  return scheme && name ? `${scheme}: ${name}` : name || scheme || "unknown";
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
    return (
      <div className="space-y-2 text-sm">
        <h3 className="font-semibold">Vocabulary term</h3>
        <p className="text-[var(--muted-foreground)]">
          {selected.id}. The vocabulary stage shows evidence for this term and its synonyms.
        </p>
      </div>
    );
  }
  if (selected.kind === "clause") {
    return (
      <div className="space-y-2 text-sm">
        <h3 className="font-semibold">Query clause</h3>
        <p className="text-[var(--muted-foreground)]">
          {selected.id}. The query stage shows counts and core coverage for this clause.
        </p>
      </div>
    );
  }
  return <PaperInspector workId={Number(selected.id)} />;
}

function PaperInspector({ workId }: { workId: number }) {
  const { project, papers } = useProject();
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
          <div className="mt-1 overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left text-[var(--muted-foreground)]">
                  <th scope="col" className="py-0.5 pr-2 font-medium">
                    Field
                  </th>
                  {sources.map((source) => (
                    <th key={source} scope="col" className="py-0.5 pr-2 font-medium">
                      {source}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="border-t border-[var(--border)]">
                {(
                  [
                    ["Abstract", (row: Record<string, unknown>) => yesNo(row["abstract"])],
                    ["Type", (row: Record<string, unknown>) => text(row["type"]) || "—"],
                    ["Language", (row: Record<string, unknown>) => text(row["language"]) || "—"],
                    [
                      "Cited by",
                      (row: Record<string, unknown>) =>
                        typeof row["cited_by"] === "number" ? String(row["cited_by"]) : "—",
                    ],
                    ["Retracted", (row: Record<string, unknown>) => yesNo(row["retracted"])],
                    ["License", (row: Record<string, unknown>) => text(row["license"]) || "—"],
                  ] as const
                ).map(([label, pick]) => (
                  <tr key={label} className="border-t border-[var(--border)]">
                    <th scope="row" className="py-0.5 pr-2 text-left font-medium">
                      {label}
                    </th>
                    {sources.map((source) => (
                      <td key={source} className="py-0.5 pr-2 tabular-nums">
                        {pick(perSource.get(source) ?? {})}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {higherSource && openalexCount != null && (
          <p className="mt-1 text-xs text-[var(--muted-foreground)]">
            {higherSource[0]} counts {String(higherSource[1])} citations; OpenAlex counts{" "}
            {openalexCount}.
          </p>
        )}
      </section>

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
