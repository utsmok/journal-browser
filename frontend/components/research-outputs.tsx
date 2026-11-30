"use client";

import * as React from "react";
import { useTranslations } from "next-intl";

import { CollapsibleCard } from "@/components/collapsible-card";
import { SourceNote } from "@/components/source-note";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import type { components } from "@/lib/api-types";

type ResearchOutput = components["schemas"]["AuthorResearchOutput"];

const SOURCE_LIMITATION_CODES: Record<ResearchOutput["source"], string[]> = {
  datacite: ["datacite-outputs"],
  zenodo: ["zenodo-outputs"],
  scholix: ["scholix-links"],
};

const SOURCE_DOCS: Record<ResearchOutput["source"], string> = {
  datacite: "https://datacite.org",
  zenodo: "https://zenodo.org",
  scholix: "https://scholexplorer.openaire.eu",
};

/**
 * Datasets and software tied to one author: creator-ORCID matches from
 * DataCite and Zenodo, plus the works Scholexplorer links to each.
 */
export function ResearchOutputsSection({ outputs }: { outputs: ResearchOutput[] }) {
  const t = useTranslations("authors");
  const tc = useTranslations("common");

  if (outputs.length === 0) return null;

  return (
    <CollapsibleCard
      id="research-outputs"
      title={t("cards.researchOutputs")}
      count={outputs.length}
      defaultOpen={false}
      compact
      contentClassName="space-y-3 text-sm [&_td]:py-1.5 [&_th]:h-8"
    >
      <p className="text-xs text-[var(--muted-foreground)]">{t("researchOutputs.intro")}</p>
      <Table>
        <caption className="sr-only">{t("researchOutputs.caption")}</caption>
        <TableHeader>
          <TableRow>
            <TableHead>{t("tables.colTitle")}</TableHead>
            <TableHead>{t("tables.colType")}</TableHead>
            <TableHead>{t("tables.colYear")}</TableHead>
            <TableHead>{t("tables.colPublisher")}</TableHead>
            <TableHead>{t("tables.colSource")}</TableHead>
            <TableHead>{t("researchOutputs.colLinkedWorks")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {outputs.map((row) => (
            <TableRow key={row.doi}>
              <TableCell className="max-w-72">
                {row.landing_url ? (
                  <a
                    href={row.landing_url}
                    target="_blank"
                    rel="noreferrer"
                    className="underline decoration-dotted underline-offset-2"
                  >
                    {row.title}
                  </a>
                ) : (
                  row.title
                )}
              </TableCell>
              <TableCell>{t(`researchOutputs.types.${row.item_type}`)}</TableCell>
              <TableCell>{row.publication_year ?? "—"}</TableCell>
              <TableCell>{row.publisher ?? "—"}</TableCell>
              <TableCell>
                <SourceNote
                  source={t(`researchOutputs.sources.${row.source}`)}
                  url={SOURCE_DOCS[row.source]}
                  howBuilt={tc(`sourceNote.explain.${row.source}Outputs`)}
                  codes={SOURCE_LIMITATION_CODES[row.source]}
                />
              </TableCell>
              <TableCell>
                {(row.works ?? []).length === 0 ? (
                  "—"
                ) : (
                  <ul className="space-y-1">
                    {(row.works ?? []).map((work) => (
                      <li key={work.pure_uuid}>
                        <a
                          href={`./${work.pure_uuid}`}
                          className="underline decoration-dotted underline-offset-2"
                        >
                          {work.title}
                        </a>
                      </li>
                    ))}
                  </ul>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </CollapsibleCard>
  );
}
