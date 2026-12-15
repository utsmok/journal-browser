"use client";

import * as React from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ApiError, mapperPost } from "@/lib/mapper/api";
import type { MissingOut } from "@/lib/mapper/vocabulary-api";

/** Missing concepts: term groups from the harvested papers that no
 * concept covers (litsearchr method, run on the server). */
export default function VocabularyMissing({
  projectId,
  flushSave,
  onCreate,
}: {
  projectId: string;
  /** Saves a pending vocabulary edit before the server-side scan. */
  flushSave: () => Promise<void>;
  onCreate: (name: string, terms: string[]) => void;
}) {
  const [report, setReport] = React.useState<MissingOut | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const scan = async () => {
    setBusy(true);
    setError(null);
    try {
      await flushSave();
      setReport(await mapperPost<MissingOut>(`/projects/${projectId}/vocabulary/missing`));
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 402
          ? "The server OpenAlex budget is used up for today; add your own key."
          : "The scan failed.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold">Missing concepts</h2>
        <Button size="sm" className="ml-auto" disabled={busy} onClick={() => void scan()}>
          {busy ? "Scanning…" : "Scan harvest terms"}
        </Button>
      </div>
      <p className="text-xs text-[var(--muted-foreground)]">
        Groups frequent terms from your harvested papers and flags groups no concept covers. Needs
        harvested papers (stage 3 harvest).
      </p>

      {error && <p className="text-sm text-[var(--destructive)]">{error}</p>}
      {report && report.n_texts === 0 && (
        <p className="text-sm text-[var(--muted-foreground)]">
          No harvested papers yet — run a harvest in the query stage first.
        </p>
      )}

      {report && report.groups.length > 0 && (
        <ul className="space-y-2">
          {report.groups.map((group) => (
            <li
              key={group.label}
              className="rounded-[var(--radius)] border border-[var(--border)] p-2"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-medium">{group.label}</span>
                {group.covered_by ? (
                  <Badge variant="muted">covered by {group.covered_by}</Badge>
                ) : (
                  <Badge variant="destructive">no concept covers this</Badge>
                )}
                {!group.covered_by && (
                  <Button
                    variant="outline"
                    size="sm"
                    className="ml-auto"
                    onClick={() => onCreate(group.label, group.terms)}
                  >
                    Create concept
                  </Button>
                )}
              </div>
              <p className="mt-1 break-words text-xs text-[var(--muted-foreground)]">
                {group.terms.join(", ")}
              </p>
            </li>
          ))}
        </ul>
      )}
      {report && report.groups.length > 0 && (
        <p className="text-xs text-[var(--muted-foreground)]">
          {report.uncovered} of {report.groups.length} groups are uncovered.
        </p>
      )}
    </section>
  );
}
