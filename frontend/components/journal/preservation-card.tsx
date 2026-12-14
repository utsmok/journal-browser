"use client";

import * as React from "react";
import { useTranslations } from "next-intl";

import { CollapsibleCard } from "@/components/collapsible-card";
import { External } from "@/components/journal/shared";
import { SourceNote } from "@/components/source-note";
import { InfoTip } from "@/components/ui/hint";
import type { Attribution, JournalDetailResponse } from "@/lib/api";

type PreservationBlock = JournalDetailResponse["preservation"];
type ArchiveRow = PreservationBlock["archives"][number];

function sourceLabel(row: ArchiveRow): "sourcePortico" | "sourceDoaj" | "sourceCrossref" {
  if (row.source === "portico") return "sourcePortico";
  if (row.source === "doaj") return "sourceDoaj";
  return "sourceCrossref";
}

function yearsLabel(row: ArchiveRow): string | null {
  if (row.years) return row.years;
  if (row.first_year != null && row.last_year != null) return `${row.first_year}-${row.last_year}`;
  return null;
}

function ArchiveLine({ archive, rows }: { archive: string; rows: ArchiveRow[] }) {
  const t = useTranslations("journals.preservation");
  const parts: React.ReactNode[] = [];
  const preserved = rows.some((row) => row.status === "preserved");
  if (preserved) parts.push(t("statusPreserved"));
  else if (rows.some((row) => row.status === "queued")) parts.push(t("statusQueued"));
  const years = [...new Set(rows.map(yearsLabel).filter((v): v is string => v !== null))];
  if (years.length > 0) parts.push(years.join(", "));
  parts.push(
    ...rows.map((row) =>
      row.url ? (
        <External key={`${row.source}-${row.url}`} href={row.url}>
          {t(sourceLabel(row))}
        </External>
      ) : (
        <React.Fragment key={row.source}>{t(sourceLabel(row))}</React.Fragment>
      ),
    ),
  );
  return (
    <>
      <dt className="font-semibold">{archive}</dt>
      <dd>
        {parts.map((part, i) => (
          <React.Fragment key={i}>
            {i > 0 && <span className="px-1 text-[var(--muted-foreground)]">·</span>}
            {part}
          </React.Fragment>
        ))}
      </dd>
    </>
  );
}

/** Archives that hold the journal's content, per the Portico holdings
 * file, the journal's DOAJ record and the archives named on Crossref work
 * deposits. When none of the three lists one, that is the finding: shown
 * plainly, with the vanished-journals study as the reason it matters. */
export function PreservationCard({
  preservation,
  attribution,
}: {
  preservation: PreservationBlock;
  attribution: Partial<Attribution>;
}) {
  const t = useTranslations("journals.preservation");
  const tc = useTranslations("common");
  const groups = new Map<string, ArchiveRow[]>();
  for (const row of preservation.archives) {
    groups.set(row.archive, [...(groups.get(row.archive) ?? []), row]);
  }

  return (
    <CollapsibleCard
      id="preservation"
      compact
      title={t("title")}
      description={<p className="text-xs text-[var(--muted-foreground)]">{t("description")}</p>}
      contentClassName="space-y-3 text-sm"
    >
      {groups.size > 0 ? (
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
          {[...groups.entries()].map(([archive, rows]) => (
            <ArchiveLine key={archive} archive={archive} rows={rows} />
          ))}
        </dl>
      ) : (
        <p className="inline-flex items-center gap-1 text-xs text-[var(--muted-foreground)]">
          <span>{t("none")}</span>
          <InfoTip
            label={t("title")}
            content={t.rich("noneHint", {
              study: (chunks) => (
                <External href="https://doi.org/10.1002/asi.24460">{chunks}</External>
              ),
            })}
          />
        </p>
      )}
      <div className="border-t border-[var(--border)] pt-3">
        <SourceNote
          {...attribution}
          codes={attribution.caveat_codes}
          howBuilt={tc("sourceNote.explain.preservation")}
        />
      </div>
    </CollapsibleCard>
  );
}
