"use client";

import { useTranslations } from "next-intl";

import { SourceNote } from "@/components/source-note";
import type { components } from "@/lib/api-types";

type OrcidEvidence = components["schemas"]["AuthorOrcidEvidence"];

/** ORCID block on the author page: the works the researcher's own ORCID
 * record claims that matched institution works by DOI, their employment
 * affiliations, and the OpenAIRE person fetched by the same ORCID. Every
 * value here is self-declared upstream, so the block carries one
 * provenance note for the whole table. */
export function OrcidEvidence({ evidence }: { evidence: OrcidEvidence }) {
  const t = useTranslations("authors");
  const codes = ["orcid-self-declared"];
  if (evidence.openaire_person) {
    codes.push("openaire-person-coverage");
  }
  const employments = evidence.employments ?? [];

  return (
    <div className="space-y-3">
      <p className="text-sm">
        {t("orcid.worksMatched", {
          matched: evidence.works_matched,
          total: evidence.works_total,
        })}
      </p>
      {employments.length > 0 && (
        <ul className="space-y-1 text-sm">
          {employments.map((e, i) => (
            <li key={`${e.org_name}-${i}`}>
              {[e.role_title, e.department_name, e.org_name].filter(Boolean).join(", ")}
              {e.start_date && (
                <span className="text-[var(--muted-foreground)]">
                  {" "}
                  {t("orcid.since", { date: e.start_date })}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {evidence.openaire_person && (
        <p className="text-sm">
          {t("orcid.openaireLinked")}
          {evidence.openaire_person.openaire_person_id && (
            <a
              className="ml-1 underline underline-offset-2"
              href={`https://explore.openaire.eu/search/person?personId=${evidence.openaire_person.openaire_person_id}`}
            >
              OpenAIRE
            </a>
          )}
        </p>
      )}
      <div className="border-t border-[var(--border)] pt-2.5">
        <SourceNote
          source="ORCID"
          url="https://orcid.org"
          codes={codes}
          howBuilt={t("orcid.howBuilt")}
        />
      </div>
    </div>
  );
}
