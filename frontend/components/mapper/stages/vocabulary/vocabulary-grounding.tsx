"use client";

import * as React from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { InfoTip } from "@/components/ui/hint";
import { useProject, useNextAction } from "@/components/mapper/workspace/project-context";
import { ApiError, mapperGet, mapperPatch, mapperPost } from "@/lib/mapper/api";
import type {
  GroundMatch,
  GroundTerm,
  OptionsStatus,
  ProbeOut,
  SapbertOut,
} from "@/lib/mapper/vocabulary-api";
import { evidenceLabel, isSynonymEvidence } from "@/lib/mapper/vocabulary-api";
import { addTerm, hasTerm, isRejected, rejectTerm, type Vocabulary } from "@/lib/mapper/vocabulary";

const BUDGET_ERROR = "The server OpenAlex budget is used up for today; add your own key.";

/** Synonym lookup per term: grounded against OpenAlex, MeSH, PubMed,
 * OLS and PubTator, with SapBERT suggestions as an opt-in. Accepted
 * matches join the concept; dismissed ones stay hidden. */
export default function VocabularyGrounding({
  projectId,
  vocab,
  phrases,
  onChange,
}: {
  projectId: string;
  vocab: Vocabulary;
  phrases: string[];
  onChange: (next: Vocabulary) => void;
}) {
  const { project } = useProject();
  const { publish } = useNextAction();
  const [conceptId, setConceptId] = React.useState<string>("");
  const [results, setResults] = React.useState<Record<string, GroundTerm>>({});
  const [withText, setWithText] = React.useState(false);
  const [withSapbert, setWithSapbert] = React.useState(false);
  const [status, setStatus] = React.useState<OptionsStatus | null>(null);
  const [busyTerm, setBusyTerm] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const concept = vocab.concepts.find((c) => c.id === conceptId) ?? vocab.concepts[0];

  React.useEffect(() => {
    mapperGet<OptionsStatus>(`/projects/${projectId}/options/status`)
      .then(setStatus)
      .catch(() => setStatus(null));
  }, [projectId]);

  // The paid aboutness call rides on every lookup while checked; the
  // bottom bar shows its price.
  React.useEffect(() => {
    if (!withText) {
      publish(null);
      return;
    }
    publish({ label: "Find synonyms", usd: 0.01, calls: { text: 1 } });
    return () => publish(null);
  }, [withText, publish]);

  const ground = async (term: string) => {
    setBusyTerm(term);
    setError(null);
    try {
      const data = await mapperPost<{ terms: GroundTerm[] }>(
        `/projects/${projectId}/vocabulary/ground`,
        { terms: [term], with_text: withText, pool: phrases.slice(0, 300) },
      );
      setResults((prev) => ({ ...prev, [term]: data.terms[0] }));
    } catch (err) {
      setError(err instanceof ApiError && err.status === 402 ? BUDGET_ERROR : "The lookup failed.");
    } finally {
      setBusyTerm(null);
    }
  };

  const sapbert = async (term: string) => {
    setBusyTerm(term);
    setError(null);
    try {
      if (!project.settings?.sapbert) {
        await mapperPatch(`/projects/${projectId}`, {
          settings: { ...project.settings, sapbert: true },
        });
      }
      const candidates = [
        ...new Set([...vocab.concepts.flatMap((c) => c.terms.map((t) => t.text)), ...phrases]),
      ].filter((text) => text.toLowerCase() !== term.toLowerCase());
      const data = await mapperPost<SapbertOut>(`/projects/${projectId}/options/synonyms`, {
        terms: [term],
        candidates: candidates.slice(0, 2000),
        top_k: 8,
      });
      const hits = (data.synonyms[term] ?? []).map((hit) => ({
        source: "sapbert",
        scheme: "embedding",
        name: hit.text,
        evidence: "sapbert",
        detail: hit.score.toFixed(3),
      }));
      setResults((prev) => ({
        ...prev,
        [term]: {
          term,
          matches: [...(prev[term]?.matches ?? []), ...hits],
          similar: prev[term]?.similar ?? [],
          unavailable: prev[term]?.unavailable ?? [],
        },
      }));
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setError("SapBERT is not enabled for this project; tick the SapBERT box and try again.");
      } else {
        setError(
          "The SapBERT lookup failed. The model may not be downloaded yet (stage 5 enables it).",
        );
      }
    } finally {
      setBusyTerm(null);
    }
  };

  if (!concept) {
    return (
      <section className="space-y-2">
        <h2 className="text-base font-semibold">Synonyms</h2>
        <p className="text-sm text-[var(--muted-foreground)]">
          Add a concept with at least one term first.
        </p>
      </section>
    );
  }

  const sapbertLine = status
    ? status.sapbert.available
      ? "available on this server"
      : (status.sapbert.reason ?? "unavailable")
    : "checking…";

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold">Synonyms</h2>
        <InfoTip
          label="synonyms"
          content="Looks each term up in MeSH, OpenAlex, PubMed, OLS and PubTator. Matches from entry terms and exact synonyms can join the concept as synonyms. Embedding neighbours are marked Similar term: probe one first (one search shows its hit count and how many core papers it finds), then decide."
        />
        <select
          value={concept.id}
          onChange={(e) => setConceptId(e.target.value)}
          className="ml-auto h-8 rounded-[var(--radius)] border border-[var(--border)] bg-transparent px-2 text-sm"
          aria-label="Concept to ground"
        >
          {vocab.concepts.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name || "Unnamed concept"}
            </option>
          ))}
        </select>
      </div>

      <div className="flex flex-wrap gap-4 text-xs text-[var(--muted-foreground)]">
        <label className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={withText}
            onChange={(e) => setWithText(e.target.checked)}
          />
          Also ask OpenAlex what the term is about ($0.01 per term)
        </label>
        <label className="flex items-center gap-1">
          <input
            type="checkbox"
            checked={withSapbert}
            onChange={(e) => setWithSapbert(e.target.checked)}
          />
          Include SapBERT suggestions (SapBERT: {sapbertLine})
        </label>
      </div>

      {error && <p className="text-sm text-[var(--destructive)]">{error}</p>}

      <ul className="space-y-3">
        {concept.terms.map((term) => (
          <li key={term.id} className="rounded-[var(--radius)] border border-[var(--border)] p-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="min-w-0 flex-1 break-words text-sm font-medium">{term.text}</span>
              <Button
                variant="outline"
                size="sm"
                disabled={busyTerm !== null}
                onClick={() => void ground(term.text)}
              >
                {busyTerm === term.text ? "Looking up…" : "Find synonyms"}
              </Button>
              {withSapbert && status?.sapbert.available && (
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={busyTerm !== null}
                  onClick={() => void sapbert(term.text)}
                >
                  {busyTerm === term.text ? "Embedding…" : "SapBERT"}
                </Button>
              )}
            </div>
            <MatchList
              projectId={projectId}
              vocab={vocab}
              conceptId={concept.id}
              result={results[term.text]}
              onChange={onChange}
            />
          </li>
        ))}
      </ul>
    </section>
  );
}

function MatchList({
  projectId,
  vocab,
  conceptId,
  result,
  onChange,
}: {
  projectId: string;
  vocab: Vocabulary;
  conceptId: string;
  result: GroundTerm | undefined;
  onChange: (next: Vocabulary) => void;
}) {
  const concept = vocab.concepts.find((c) => c.id === conceptId);
  const [probes, setProbes] = React.useState<Record<string, ProbeOut | "busy" | "error">>({});

  const probe = async (name: string) => {
    setProbes((prev) => ({ ...prev, [name]: "busy" }));
    try {
      const data = await mapperPost<ProbeOut>(`/projects/${projectId}/vocabulary/probe`, {
        term: name,
      });
      setProbes((prev) => ({ ...prev, [name]: data }));
    } catch {
      setProbes((prev) => ({ ...prev, [name]: "error" }));
    }
  };

  if (!result || !concept) return null;

  const rows: GroundMatch[] = result.matches.filter(
    (m) =>
      !hasTerm(concept, m.name) &&
      !isRejected(concept, m.name) &&
      m.name.toLowerCase() !== result.term.toLowerCase(),
  );
  const similar: GroundMatch[] = result.similar
    .filter((s) => !hasTerm(concept, s.text) && !isRejected(concept, s.text))
    .map((s) => ({
      source: "embedding",
      scheme: "embedding",
      name: s.text,
      evidence: "embedding",
      detail: `cosine ${s.cosine.toFixed(2)}`,
    }));

  const act = (name: string, accept: boolean) => {
    onChange(accept ? addTerm(vocab, conceptId, name) : rejectTerm(vocab, conceptId, name));
  };

  return (
    <div className="mt-2 space-y-2">
      {rows.length === 0 && similar.length === 0 && (
        <p className="text-xs text-[var(--muted-foreground)]">
          {result.unavailable.length > 0
            ? "No matches; some sources were unreachable."
            : "No matches."}
        </p>
      )}
      <ul className="space-y-1">
        {rows.map((m) => (
          <li
            key={`${m.source}-${m.name}-${m.evidence}`}
            className="flex flex-wrap items-center gap-2"
          >
            <span className="min-w-0 flex-1 break-words text-sm">{m.name}</span>
            {isSynonymEvidence(m.evidence) && <Badge variant="secondary">Synonym</Badge>}
            {(m.evidence === "embedding" || m.evidence === "sapbert") && (
              <Badge variant="outline">Similar term</Badge>
            )}
            <Badge variant="outline">{evidenceLabel(m.evidence)}</Badge>
            {m.works_count !== undefined && (
              <span className="tabular-nums text-xs text-[var(--muted-foreground)]">
                {m.works_count.toLocaleString()} works
              </span>
            )}
            {m.detail && <span className="text-xs text-[var(--muted-foreground)]">{m.detail}</span>}
            <Button variant="ghost" size="sm" onClick={() => act(m.name, true)}>
              Add
            </Button>
            <Button variant="ghost" size="sm" onClick={() => act(m.name, false)}>
              Dismiss
            </Button>
          </li>
        ))}
        {similar.map((s) => {
          const probed = probes[s.name];
          const ready = probed !== undefined && probed !== "busy" && probed !== "error";
          return (
            <li key={`similar-${s.name}`} className="flex flex-wrap items-center gap-2">
              <span className="min-w-0 flex-1 break-words text-sm">{s.name}</span>
              <Badge variant="outline">Similar term</Badge>
              <span className="text-xs text-[var(--muted-foreground)]">{s.detail}</span>
              {ready && (
                <span className="tabular-nums text-xs text-[var(--muted-foreground)]">
                  {probed.hits.toLocaleString()} hits · {probed.core_found} of {probed.n_core} core
                  papers
                </span>
              )}
              {probed === "error" && (
                <span className="text-xs text-[var(--destructive)]">Probe failed.</span>
              )}
              <Button
                variant="ghost"
                size="sm"
                disabled={probed === "busy"}
                onClick={() => void probe(s.name)}
              >
                {probed === "busy" ? "Probing…" : "Probe"}
              </Button>
              <Button variant="ghost" size="sm" disabled={!ready} onClick={() => act(s.name, true)}>
                Add
              </Button>
              <Button variant="ghost" size="sm" onClick={() => act(s.name, false)}>
                Dismiss
              </Button>
            </li>
          );
        })}
      </ul>
      {result.unavailable.length > 0 && (
        <p className="text-xs text-[var(--muted-foreground)]">
          Unreachable:{" "}
          {result.unavailable.map((u) => `${u.source} (${u.reason.split(":")[0]})`).join(", ")}
        </p>
      )}
    </div>
  );
}
