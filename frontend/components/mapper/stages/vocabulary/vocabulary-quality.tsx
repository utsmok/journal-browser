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
import { useJob } from "@/lib/mapper/use-job";
import { ApiError, mapperGet, mapperPost } from "@/lib/mapper/api";
import type { BackgroundStatus, ChecksOut, KeynessOut } from "@/lib/mapper/vocabulary-api";
import type { Vocabulary } from "@/lib/mapper/vocabulary";
import { VOCAB_CHECKS_KEY } from "@/components/mapper/inspector";

const BUDGET_ERROR = "The server OpenAlex budget is used up for today; add your own key.";

/** Background sample, keyness, and the five term checks. All three read
 * the saved vocabulary on the server; the sample build runs as a job. */
export default function VocabularyQuality({
  projectId,
  vocab,
  flushSave,
}: {
  projectId: string;
  vocab: Vocabulary;
  /** Saves a pending vocabulary edit before the server-side runs. */
  flushSave: () => Promise<void>;
}) {
  const queryClient = useQueryClient();
  const [background, setBackground] = React.useState<BackgroundStatus>(null);
  const [loaded, setLoaded] = React.useState(false);
  const [keyness, setKeyness] = React.useState<KeynessOut | null>(null);
  const [checks, setChecks] = React.useState<ChecksOut | null>(null);
  const [jobId, setJobId] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState<"keyness" | "checks" | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    mapperGet<{ background: BackgroundStatus }>(`/projects/${projectId}/vocabulary/background`)
      .then((data) => {
        setBackground(data.background);
        setLoaded(true);
      })
      .catch(() => setLoaded(true));
  }, [projectId]);

  const job = useJob(projectId, jobId, {
    onDone: () => {
      mapperGet<{ background: BackgroundStatus }>(`/projects/${projectId}/vocabulary/background`)
        .then((data) => setBackground(data.background))
        .catch(() => undefined);
    },
  });

  const buildBackground = async () => {
    setError(null);
    try {
      const data = await mapperPost<{ job_id: string }>(
        `/projects/${projectId}/vocabulary/background`,
      );
      setJobId(data.job_id);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 402
          ? BUDGET_ERROR
          : "Could not start the background job.",
      );
    }
  };

  const runKeyness = async () => {
    setBusy("keyness");
    setError(null);
    try {
      await flushSave();
      setKeyness(await mapperPost<KeynessOut>(`/projects/${projectId}/vocabulary/keyness`, {}));
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) {
        setError("The background sample is missing; build it first.");
      } else {
        setError(
          err instanceof ApiError && err.status === 402 ? BUDGET_ERROR : "The keyness run failed.",
        );
      }
    } finally {
      setBusy(null);
    }
  };

  const runChecks = async () => {
    setBusy("checks");
    setError(null);
    try {
      await flushSave();
      const data = await mapperPost<ChecksOut>(`/projects/${projectId}/vocabulary/checks`, {});
      setChecks(data);
      // Shared with the inspector so a selected term can show its flags.
      queryClient.setQueryData<ChecksOut>(VOCAB_CHECKS_KEY(projectId), data);
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 402 ? BUDGET_ERROR : "The term checks failed.",
      );
    } finally {
      setBusy(null);
    }
  };

  const nTerms = vocab.concepts.reduce((sum, c) => sum + c.terms.length, 0);

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold">Background and term checks</h2>
      </div>
      {error && <p className="text-sm text-[var(--destructive)]">{error}</p>}

      <div className="space-y-1">
        <h3 className="text-sm font-semibold">Background sample</h3>
        <p className="text-xs text-[var(--muted-foreground)]">
          2,000 OpenAlex abstracts, sampled once. Keyness compares your terms against it.
        </p>
        {background ? (
          <p className="text-sm">
            {background.n?.toLocaleString()} abstracts, built{" "}
            {background.built_at ? new Date(background.built_at).toLocaleDateString() : "earlier"}
            {background.seed !== null ? `, sample seed ${background.seed}` : ""}
          </p>
        ) : (
          loaded && (
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={job.running}
                onClick={() => void buildBackground()}
              >
                Build background sample
              </Button>
              {job.running && (
                <span className="text-xs text-[var(--muted-foreground)]">Pulling abstracts…</span>
              )}
            </div>
          )
        )}
        {job.job?.status === "failed" && (
          <p className="text-sm text-[var(--destructive)]">
            {job.job.error || "The background job failed."}
          </p>
        )}
      </div>

      <div className="space-y-2">
        <h3 className="text-sm font-semibold">Keyness</h3>
        <p className="text-xs text-[var(--muted-foreground)]">Runs on the saved vocabulary.</p>
        <Button size="sm" disabled={!background || busy !== null} onClick={() => void runKeyness()}>
          {busy === "keyness" ? "Computing…" : "Compute keyness"}
        </Button>
        {keyness && (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Term</TableHead>
                <TableHead hint="How many of your core and included papers contain the term.">
                  Core docs
                </TableHead>
                <TableHead hint="How many of the 2,000 background abstracts contain the term.">
                  Background docs
                </TableHead>
                <TableHead hint="Dunning's G². Above 10.83 the term appears in core papers far more than chance (p < 0.001).">
                  G²
                </TableHead>
                <TableHead hint="How many times more often the term shows up in core papers than in the background; the sort key.">
                  Log ratio
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {keyness.results.map((row) => (
                <TableRow key={row.term}>
                  <TableCell>{row.term}</TableCell>
                  <TableCell className="tabular-nums">{row.df_core}</TableCell>
                  <TableCell className="tabular-nums">{row.df_background}</TableCell>
                  <TableCell className="tabular-nums">
                    {row.g2}
                    {row.flagged && (
                      <Badge variant="destructive" className="ml-2">
                        p &lt; 0.001
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className="tabular-nums">{row.log_ratio}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>

      <div className="space-y-2">
        <h3 className="text-sm font-semibold">Term checks</h3>
        <p className="text-xs text-[var(--muted-foreground)]">
          Five checks per term against OpenAlex; a flag is a warning, not a verdict. Runs on the
          saved vocabulary ({nTerms} terms).
        </p>
        <Button
          size="sm"
          disabled={nTerms === 0 || busy !== null || job.running}
          onClick={() => void runChecks()}
        >
          {busy === "checks" ? "Checking…" : "Run term checks"}
        </Button>
        {checks && (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Term</TableHead>
                <TableHead hint="Search count divided by the exact-phrase count. Flagged above 1.5 with a gap over 10: the stem matches far more than the phrase, like oxygenator also matching oxygen.">
                  Stem drift
                </TableHead>
                <TableHead hint="The quoted plural found more works than the bare singular. OpenAlex's stemmer misses some plurals; the suggestion is the plural form.">
                  Under-match
                </TableHead>
                <TableHead hint="The term's top hits sit closer to another concept than to this one, or to no concept at all.">
                  Topic drift
                </TableHead>
                <TableHead hint="Works this term finds that no other term of the concept finds. Flagged when it adds nothing.">
                  Unique yield
                </TableHead>
                <TableHead hint="How many of the project's core papers this term finds.">
                  Core papers
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {checks.results.map((row) => (
                <TableRow key={`${row.concept}-${row.term}`}>
                  <TableCell>
                    <span className="block break-words">{row.term}</span>
                    {row.concept && (
                      <span className="text-xs text-[var(--muted-foreground)]">{row.concept}</span>
                    )}
                  </TableCell>
                  <TableCell>
                    <FlagCell
                      flagged={row.stem_drift.flagged}
                      detail={
                        row.stem_drift.ratio !== null
                          ? `${row.stem_drift.search.toLocaleString()} vs ${row.stem_drift.exact.toLocaleString()}`
                          : "no exact hits"
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <FlagCell
                      flagged={row.under_match.flagged}
                      detail={
                        row.under_match.flagged
                          ? `try "${row.under_match.suggestion}"`
                          : `${row.under_match.bare.toLocaleString()} vs ${row.under_match.quoted_plural.toLocaleString()}`
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <FlagCell
                      flagged={row.topic_drift.flagged}
                      detail={
                        row.topic_drift.flagged && row.topic_drift.other_concept
                          ? `closer to ${row.topic_drift.other_concept}`
                          : "ok"
                      }
                    />
                  </TableCell>
                  <TableCell>
                    <FlagCell
                      flagged={row.unique_yield.flagged}
                      detail={`${row.unique_yield.unique.toLocaleString()} of ${row.unique_yield.hits.toLocaleString()}`}
                    />
                  </TableCell>
                  <TableCell className="tabular-nums">
                    {row.core_coverage.core_found} core
                    {row.core_coverage.hits > 0 && (
                      <span className="text-xs text-[var(--muted-foreground)]">
                        {" "}
                        of {row.core_coverage.hits.toLocaleString()} hits
                      </span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>
    </section>
  );
}

function FlagCell({ flagged, detail }: { flagged: boolean; detail: string }) {
  if (flagged) return <Badge variant="destructive">{detail}</Badge>;
  return (
    <span className="text-xs text-[var(--muted-foreground)]">
      {detail === "ok" ? "ok" : detail}
    </span>
  );
}
