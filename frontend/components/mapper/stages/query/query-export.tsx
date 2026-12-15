"use client";

import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { exportQueries } from "@/lib/mapper/query-export";

/** Copy the compiled query into PubMed, Scopus and Web of Science
syntax through @iebh/polyglot. The input is the backend's compiled
query string, so the export matches what OpenAlex runs. */
export function QueryExport({ queryString }: { queryString: string }) {
  const rows = useMemo(() => exportQueries(queryString), [queryString]);
  const [copied, setCopied] = useState<string | null>(null);

  if (rows.length === 0) {
    return <p className="text-sm text-[var(--muted-foreground)]">Build a query to export it.</p>;
  }

  const copy = async (id: string, query: string) => {
    await navigator.clipboard.writeText(query);
    setCopied(id);
    setTimeout(() => setCopied((current) => (current === id ? null : current)), 1500);
  };

  return (
    <div className="space-y-3 text-sm">
      <p className="text-xs text-[var(--muted-foreground)]">
        Stemming differs between databases. Compare hit counts in each database before relying on
        the export.
      </p>
      {rows.map((row) => (
        <div key={row.id} className="flex items-start gap-2">
          <Button variant="outline" size="sm" onClick={() => copy(row.id, row.query)}>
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
