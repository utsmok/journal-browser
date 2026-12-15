"use client";

import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { MapperPaper } from "@/lib/mapper/api";
import { ApiError, mapperGet, mapperPatch, mapperPost, type MapperProject } from "@/lib/mapper/api";
import {
  addGroupAsMapAxis,
  withTopicGroups,
  type TopicGroup,
  type Vocabulary,
} from "@/lib/mapper/vocabulary";
import {
  TOPIC_SCHEME_LABELS,
  type ConsensusOut,
  type CrosswalkOut,
  type SideBySideOut,
} from "@/lib/mapper/vocabulary-api";

/** Topics side by side for one work, plus the co-assignment crosswalk
 * built from the project's own works. The crosswalk's consensus groups
 * become map axis candidates (`vocabulary.topic_groups`) and can be
 * written straight into the map spec as rows. */
export default function VocabularyTopics({
  projectId,
  papers,
  vocab,
  onChange,
}: {
  projectId: string;
  papers: MapperPaper[];
  vocab: Vocabulary;
  onChange: (next: Vocabulary) => void;
}) {
  const queryClient = useQueryClient();
  const usable = papers.filter((p) => p.state !== "excluded");
  const [workId, setWorkId] = React.useState<number | "">("");
  const [groups, setGroups] = React.useState<SideBySideOut["groups"] | null>(null);
  const [crosswalk, setCrosswalk] = React.useState<CrosswalkOut | null>(null);
  const [withValidation, setWithValidation] = React.useState(true);
  const [withEmbedding, setWithEmbedding] = React.useState(false);
  const [consensus, setConsensus] = React.useState<TopicGroup[]>(() => vocab.topicGroups ?? []);
  const [axisNote, setAxisNote] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const showTopics = async () => {
    if (workId === "") return;
    setBusy("topics");
    setError(null);
    try {
      const data = await mapperGet<SideBySideOut>(`/projects/${projectId}/topics/side-by-side`, {
        work_id: workId,
      });
      setGroups(data.groups);
    } catch {
      setError("The topic view failed to load.");
    } finally {
      setBusy(null);
    }
  };

  const buildCrosswalk = async () => {
    setBusy("crosswalk");
    setError(null);
    try {
      const data = await mapperPost<CrosswalkOut>(`/projects/${projectId}/topics/crosswalk`, {
        with_validation: withValidation,
        with_embedding: withEmbedding,
      });
      setCrosswalk(data);
    } catch {
      setError("The crosswalk build failed.");
    } finally {
      setBusy(null);
    }
  };

  const buildConsensus = async () => {
    setBusy("consensus");
    setError(null);
    try {
      const data = await mapperGet<ConsensusOut>(`/projects/${projectId}/topics/consensus`);
      setConsensus(data.groups);
      // The spec editor reads the groups from the project vocabulary.
      onChange(withTopicGroups(vocab, data.groups));
    } catch {
      setError("The consensus groups failed to load.");
    } finally {
      setBusy(null);
    }
  };

  const sendAsAxis = async (group: TopicGroup) => {
    setBusy(group.label);
    setError(null);
    setAxisNote(null);
    try {
      // Read the fresh spec: the map stage may have changed it since
      // this workspace loaded.
      const fresh = await mapperGet<MapperProject>(`/projects/${projectId}`);
      await mapperPatch(`/projects/${projectId}`, {
        map_spec: addGroupAsMapAxis(fresh.map_spec, group),
      });
      void queryClient.invalidateQueries({ queryKey: ["mapper", "project", projectId] });
      setAxisNote(`"${group.label}" is now a row in the map specification.`);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 422
          ? "The map specification rejected the row; open it in the map stage and check the ids."
          : "The map specification could not be updated.",
      );
    } finally {
      setBusy(null);
    }
  };

  return (
    <section className="space-y-4">
      <h2 className="text-base font-semibold">Topics</h2>

      <div className="space-y-2">
        <p className="text-xs text-[var(--muted-foreground)]">
          One paper&apos;s topic labels from every source, grouped when the labels agree.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={workId}
            onChange={(e) => setWorkId(e.target.value === "" ? "" : Number(e.target.value))}
            className="h-8 max-w-xs rounded-[var(--radius)] border border-[var(--border)] bg-transparent px-2 text-sm"
            aria-label="Paper"
          >
            <option value="">Pick a paper…</option>
            {usable.map((p) => (
              <option key={p.work_id} value={p.work_id}>
                {(p.work.title || String(p.work_id)).slice(0, 80)} ({p.state})
              </option>
            ))}
          </select>
          <Button
            variant="outline"
            size="sm"
            disabled={workId === "" || busy !== null}
            onClick={() => void showTopics()}
          >
            {busy === "topics" ? "Loading…" : "Show topics"}
          </Button>
        </div>
        {groups &&
          (groups.length === 0 ? (
            <p className="text-sm text-[var(--muted-foreground)]">
              This paper has no stored topics; harvest papers carry them.
            </p>
          ) : (
            <ul className="space-y-1.5">
              {groups.map((group, i) => (
                <li
                  key={i}
                  className="flex flex-wrap items-center gap-1.5 rounded-[var(--radius)] border border-[var(--border)] p-2"
                >
                  {group.members.map((chip) => (
                    <Badge
                      key={`${chip.scheme}-${chip.name}`}
                      variant={chip.group_method === "similar" ? "outline" : "secondary"}
                      className="max-w-full normal-case"
                    >
                      <span className="truncate">
                        {TOPIC_SCHEME_LABELS[chip.scheme] ?? chip.scheme}: {chip.name}
                        {typeof chip.score === "number" ? ` (${chip.score.toFixed(2)})` : ""}
                      </span>
                      {chip.group_method === "similar" && (
                        <span className="ml-1 text-[var(--muted-foreground)]">similar</span>
                      )}
                    </Badge>
                  ))}
                </li>
              ))}
            </ul>
          ))}
      </div>

      <div className="space-y-2">
        <h3 className="text-sm font-semibold">Crosswalk</h3>
        <p className="text-xs text-[var(--muted-foreground)]">
          Counts which topic labels the same papers carry in two schemes; keeps pairs supported by
          at least five works. Reads your stored works, no external calls.
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <Button
            variant="outline"
            size="sm"
            disabled={busy !== null}
            onClick={() => void buildCrosswalk()}
          >
            {busy === "crosswalk" ? "Building…" : "Build crosswalk"}
          </Button>
          <label className="flex items-center gap-1 text-xs text-[var(--muted-foreground)]">
            <input
              type="checkbox"
              checked={withValidation}
              onChange={(e) => setWithValidation(e.target.checked)}
            />
            Hold out 20% of works and check link ranks
          </label>
          <label className="flex items-center gap-1 text-xs text-[var(--muted-foreground)]">
            <input
              type="checkbox"
              checked={withEmbedding}
              onChange={(e) => setWithEmbedding(e.target.checked)}
            />
            Also match labels across schemes by embedding
          </label>
        </div>
        {crosswalk && (
          <div className="space-y-2">
            <p className="text-sm">{crosswalk.links} links kept.</p>
            {crosswalk.embedding && (
              <p className="text-xs text-[var(--muted-foreground)]">
                {crosswalk.embedding.links} embedding matches stored. They are candidates only:
                embedding similarity is not evidence, so the query never reads them.
              </p>
            )}
            {crosswalk.validation && (
              <p className="text-sm text-[var(--muted-foreground)]">
                Held-out check over {crosswalk.validation.works_fit} fitting works:{" "}
                {crosswalk.validation.spearman !== null
                  ? `rank correlation ${crosswalk.validation.spearman.toFixed(2)} across ${crosswalk.validation.pairs_common} shared pairs`
                  : `too few shared pairs to score (${crosswalk.validation.pairs_common})`}
                .
              </p>
            )}
            {crosswalk.pairs.length > 0 && (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Scheme A term</TableHead>
                    <TableHead>Scheme B term</TableHead>
                    <TableHead hint="How often scheme B carries term B when scheme A carries term A.">
                      P(B|A)
                    </TableHead>
                    <TableHead hint="Pointwise mutual information against the background rate; higher means the pair occurs together more than chance.">
                      PMI
                    </TableHead>
                    <TableHead hint="Overlap of the two term's work sets, 1 means identical.">
                      Jaccard
                    </TableHead>
                    <TableHead hint="Works supporting the pair.">Works</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {crosswalk.pairs.map((pair) => (
                    <TableRow
                      key={`${pair.scheme_a}-${pair.term_a}-${pair.scheme_b}-${pair.term_b}`}
                    >
                      <TableCell className="break-words">
                        {pair.scheme_a}: {pair.term_a}
                      </TableCell>
                      <TableCell className="break-words">
                        {pair.scheme_b}: {pair.term_b}
                      </TableCell>
                      <TableCell className="tabular-nums">{pair.p_b_given_a}</TableCell>
                      <TableCell className="tabular-nums">{pair.pmi}</TableCell>
                      <TableCell className="tabular-nums">{pair.jaccard}</TableCell>
                      <TableCell className="tabular-nums">{pair.support}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
        )}
      </div>
      <div className="space-y-2">
        <h3 className="text-sm font-semibold">Consensus groups</h3>
        <p className="text-xs text-[var(--muted-foreground)]">
          Topic labels the crosswalk ties together across schemes. They give the map rows that do
          not follow one source&apos;s bias, and stay available to the map specification editor.
        </p>
        <div className="flex flex-wrap items-center gap-3">
          <Button
            variant="outline"
            size="sm"
            disabled={busy !== null}
            onClick={() => void buildConsensus()}
          >
            {busy === "consensus" ? "Grouping…" : "Build consensus groups"}
          </Button>
          {consensus.length > 0 && (
            <span className="text-xs text-[var(--muted-foreground)]">
              {consensus.length} groups, saved with the project vocabulary.
            </span>
          )}
        </div>
        {consensus.length > 0 && (
          <ul className="space-y-1.5">
            {consensus.map((group) => (
              <li
                key={group.label}
                className="flex flex-wrap items-center gap-2 rounded-[var(--radius)] border border-[var(--border)] p-2"
              >
                <span className="min-w-0 flex-1 break-words text-sm font-medium">
                  {group.label}
                </span>
                {group.sources.map((scheme) => (
                  <Badge key={scheme} variant="outline">
                    {TOPIC_SCHEME_LABELS[scheme] ?? scheme}
                  </Badge>
                ))}
                <span className="text-xs text-[var(--muted-foreground)]">
                  {group.terms.join(" · ")}
                </span>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busy !== null}
                  onClick={() => void sendAsAxis(group)}
                >
                  {busy === group.label ? "Adding…" : "Use as map axis"}
                </Button>
              </li>
            ))}
          </ul>
        )}
        {axisNote && <p className="text-sm text-[var(--muted-foreground)]">{axisNote}</p>}
      </div>
      {error && <p className="text-sm text-[var(--destructive)]">{error}</p>}
    </section>
  );
}
