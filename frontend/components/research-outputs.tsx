"use client";

import * as React from "react";
import { useTranslations } from "next-intl";

import { CardPager } from "@/components/card-pager";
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

/** Rows per page, like the author page's other long tables. */
const PAGE_SIZE = 10;

/**
 * Datasets and software tied to one author: creator-ORCID matches from
 * DataCite and Zenodo, plus the works Scholexplorer links to each.
 */
export function ResearchOutputsSection({ outputs }: { outputs: ResearchOutput[] }) {
  const t = useTranslations("authors");
  const tc = useTranslations("common");
  const [page, setPage] = React.useState(1);

  if (outputs.length === 0) return null;
  const pages = Math.ceil(outputs.length / PAGE_SIZE);
  const rows = outputs.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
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
          {rows.map((row) => (
            <TableRow key={row.doi}>
              <TableCell className="max-w-72">
                {/* Scholexplorer targets carry no landing page; their DOI
                    still resolves to the record. */}
                <a
                  href={row.landing_url || `https://doi.org/${row.doi}`}
                  target="_blank"
                  rel="noreferrer"
                  className="underline decoration-dotted underline-offset-2"
                >
                  {row.title}
                </a>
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
                        {/* OJB has no page per work; the DOI is the stable
                            place to read it. */}
                        {work.doi ? (
                          <a
                            href={`https://doi.org/${work.doi}`}
                            target="_blank"
                            rel="noreferrer"
                            className="underline decoration-dotted underline-offset-2"
                          >
                            {work.title}
                          </a>
                        ) : (
                          work.title
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
      {pages > 1 && (
        <CardPager
          page={page}
          pages={pages}
          total={outputs.length}
          onPage={setPage}
          label={t("detail.pagerOutputs")}
        />
      )}
    </CollapsibleCard>
  );
}
