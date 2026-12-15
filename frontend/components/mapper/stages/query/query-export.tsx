"use client";

import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { mapperPost } from "@/lib/mapper/api";
import { exportQueries } from "@/lib/mapper/query-export";
import type { DialectQueryOut } from "@/lib/mapper/query-api";

type Dialects = {
  epmc: DialectQueryOut;
  pubmed: DialectQueryOut;
  s2: DialectQueryOut;
};

/** Copy the compiled query into PubMed, Europe PMC, Semantic Scholar,
Ovid MEDLINE, Scopus and Web of Science syntax. The polyglot rows
rebuild the backend's query string per engine; the compiled rows come
straight from the backend compilers (they carry MeSH headings). Every
copy is logged on the project so the report tab can show the query. */
export function QueryExport({
  projectId,
  queryString,
  dialects,
}: {
  projectId: string;
  queryString: string;
  dialects?: Dialects;
}) {
  const rows = useMemo(() => exportQueries(queryString), [queryString]);
  const [copied, setCopied] = useState<string | null>(null);

  if (rows.length === 0 && !dialects?.pubmed.query) {
    return <p className="text-sm text-[var(--muted-foreground)]">Build a query to export it.</p>;
  }

  const copy = async (id: string, query: string) => {
    await navigator.clipboard.writeText(query);
    setCopied(id);
    setTimeout(() => setCopied((current) => (current === id ? null : current)), 1500);
    // fire and forget: the export lands in the project log (204 empty)
    void mapperPost(`/projects/${projectId}/query/export`, { query }).catch(() => {});
  };

  const compiled: { id: string; label: string; row: DialectQueryOut }[] = dialects
    ? [
        { id: "pubmed", label: "PubMed (native)", row: dialects.pubmed },
        { id: "epmc", label: "Europe PMC", row: dialects.epmc },
        { id: "s2", label: "Semantic Scholar", row: dialects.s2 },
      ].filter((entry) => entry.row.query)
    : [];

  return (
    <div className="space-y-3 text-sm">
      <p className="text-xs text-[var(--muted-foreground)]">
        Stemming differs between databases. Compare hit counts in each database before relying on
        the export.
      </p>
      {compiled.map((entry) => (
        <div key={entry.id} className="flex items-start gap-2">
          <Button variant="outline" size="sm" onClick={() => void copy(entry.id, entry.row.query)}>
            {copied === entry.id ? "Copied" : `Copy ${entry.label}`}
          </Button>
          <code className="min-w-0 flex-1 break-words rounded-[var(--radius)] bg-[var(--muted)] px-2 py-1 text-xs">
            {entry.row.query}
          </code>
        </div>
      ))}
      {compiled.length > 0 &&
        compiled
          .filter((entry) => entry.row.warnings.length > 0)
          .map((entry) =>
            entry.row.warnings.map((warning) => (
              <p key={`${entry.id}-${warning}`} className="text-xs text-[var(--muted-foreground)]">
                {entry.label}: {warning}
              </p>
            )),
          )}
      {rows.map((row) => (
        <div key={row.id} className="flex items-start gap-2">
          <Button variant="outline" size="sm" onClick={() => void copy(row.id, row.query)}>
            {copied === row.id ? "Copied" : `Copy ${row.label}`}
          </Button>
          <code className="min-w-0 flex-1 break-words rounded-[var(--radius)] bg-[var(--muted)] px-2 py-1 text-xs">
            {row.query}
          </code>
        </div>
      ))}
    </div>
  );
}
