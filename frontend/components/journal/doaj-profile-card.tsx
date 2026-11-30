"use client";

import * as React from "react";
import { useTranslations } from "next-intl";

import { CollapsibleCard } from "@/components/collapsible-card";
import { SourceNote } from "@/components/source-note";
import type { Attribution } from "@/lib/api";

export type DoajProfile = {
  doaj_licenses?: string[] | null;
  doaj_persistence?: string[] | null;
  doaj_languages?: string[] | null;
  doaj_subjects?: string[] | null;
  doaj_oa_start?: number | null;
  doaj_boai?: boolean | null;
  doaj_review_process?: string | null;
};

/** License, preservation and journal-policy details from the journal's
 * DOAJ record. Rendered only when the record carries at least one of the
 * fields. */
export function DoajProfileCard({
  profile,
  attribution,
}: {
  profile: DoajProfile;
  attribution: Partial<Attribution>;
}) {
  const t = useTranslations("journals");
  const tc = useTranslations("common");
  const licenses = profile.doaj_licenses ?? [];
  const persistence = profile.doaj_persistence ?? [];
  const languages = profile.doaj_languages ?? [];
  const subjects = profile.doaj_subjects ?? [];
  const empty =
    licenses.length === 0 &&
    persistence.length === 0 &&
    languages.length === 0 &&
    subjects.length === 0 &&
    profile.doaj_oa_start == null &&
    profile.doaj_boai == null &&
    !profile.doaj_review_process;
  if (empty) return null;

  return (
    <CollapsibleCard
      id="doaj-profile"
      compact
      title={t("doajProfile.title")}
      description={
        <p className="text-xs text-[var(--muted-foreground)]">{t("doajProfile.description")}</p>
      }
      contentClassName="space-y-3 text-sm"
    >
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
        {licenses.length > 0 && (
          <>
            <dt className="font-semibold">{t("doajProfile.licenses")}</dt>
            <dd>{licenses.join(", ")}</dd>
          </>
        )}
        {persistence.length > 0 && (
          <>
            <dt className="font-semibold">{t("doajProfile.preservation")}</dt>
            <dd>{persistence.join(", ")}</dd>
          </>
        )}
        {languages.length > 0 && (
          <>
            <dt className="font-semibold">{t("doajProfile.languages")}</dt>
            <dd>{languages.join(", ")}</dd>
          </>
        )}
        {subjects.length > 0 && (
          <>
            <dt className="font-semibold">{t("doajProfile.subjects")}</dt>
            <dd>{subjects.join(", ")}</dd>
          </>
        )}
        {profile.doaj_oa_start != null && (
          <>
            <dt className="font-semibold">{t("doajProfile.oaStart")}</dt>
            <dd className="tabular-nums">{profile.doaj_oa_start}</dd>
          </>
        )}
        {profile.doaj_boai != null && (
          <>
            <dt className="font-semibold">{t("doajProfile.boai")}</dt>
            <dd>{profile.doaj_boai ? t("doajProfile.boaiYes") : t("doajProfile.boaiNo")}</dd>
          </>
        )}
        {profile.doaj_review_process && (
          <>
            <dt className="font-semibold">{t("doajProfile.review")}</dt>
            <dd>{profile.doaj_review_process}</dd>
          </>
        )}
      </dl>
      <div className="border-t border-[var(--border)] pt-3">
        <SourceNote
          {...attribution}
          codes={attribution.caveat_codes}
          howBuilt={tc("sourceNote.explain.doajJournalFields")}
        />
      </div>
    </CollapsibleCard>
  );
}
