"use client";

import { Check, Copy } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { SourceNote } from "@/components/source-note";
import { useInstitution } from "@/hooks/use-institution";
import { apiGet } from "@/lib/api";

type CitationResponse = {
  doi: string;
  style: string;
  citation: string;
  source: string;
};

/** Citation count from OpenCitations, shown only on rows whose DOI has
 * no OpenAlex record (the journal works tab labels the source; the two
 * counts never blend). */
export function OpenCitationsCitation({ count }: { count: number }) {
  const t = useTranslations("workSignals");
  return (
    <span className="inline-flex items-center gap-1 text-xs tabular-nums text-[var(--muted-foreground)]">
      {t("citations", { count })}
      <SourceNote
        source="OpenCitations"
        codes={["opencitations-counts"]}
        howBuilt={t("citationsHowBuilt")}
      />
    </span>
  );
}

/** Link to the retraction notice Crossref records for a retracted work. */
export function RetractionNotice({ doi }: { doi: string }) {
  const t = useTranslations("workSignals");
  return (
    <span className="inline-flex items-center gap-1 text-xs">
      <a
        href={`https://doi.org/${doi}`}
        target="_blank"
        rel="noopener noreferrer"
        className="underline decoration-dotted underline-offset-2 hover:text-[var(--foreground)]"
      >
        {t("retractionNotice")}
      </a>
      <SourceNote
        source="Crossref"
        codes={["crossref-retractions"]}
        howBuilt={t("retractionHowBuilt")}
      />
    </span>
  );
}

/** Link to the free copy Europe PMC holds (PubMed-indexed works only). */
export function EuropePmcLink({ pmcid }: { pmcid: string }) {
  const t = useTranslations("workSignals");
  return (
    <span className="inline-flex items-center gap-1 text-xs">
      <a
        href={`https://europepmc.org/articles/${pmcid}`}
        target="_blank"
        rel="noopener noreferrer"
        className="underline decoration-dotted underline-offset-2 hover:text-[var(--foreground)]"
      >
        {t("freeFullText")}
      </a>
      <SourceNote
        source="Europe PMC"
        codes={["europepmc-fulltext"]}
        howBuilt={t("freeFullTextHowBuilt")}
      />
    </span>
  );
}

/** Copies a rendered citation (APA-like) for the row's DOI, fetched
 * from doi.org through the backend and cached there. */
export function CopyCitationButton({ doi }: { doi: string }) {
  const t = useTranslations("workSignals");
  const inst = useInstitution();
  const [state, setState] = React.useState<"idle" | "busy" | "done" | "error">("idle");
  const timer = React.useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  React.useEffect(() => () => clearTimeout(timer.current), []);

  const copy = async () => {
    setState("busy");
    try {
      const res = await apiGet<CitationResponse>(`/${inst}/works/citation`, { doi });
      await navigator.clipboard.writeText(res.citation);
      setState("done");
      timer.current = setTimeout(() => setState("idle"), 2000);
    } catch {
      setState("error");
      timer.current = setTimeout(() => setState("idle"), 2000);
    }
  };

  return (
    <span className="inline-flex items-center gap-1 text-xs">
      <button
        type="button"
        onClick={copy}
        disabled={state === "busy"}
        className="inline-flex items-center gap-1 rounded-[var(--radius)] border border-[var(--border)] px-1.5 py-0.5 text-[var(--muted-foreground)] hover:text-[var(--foreground)] disabled:opacity-50"
      >
        {state === "done" ? (
          <Check aria-hidden className="size-3" />
        ) : (
          <Copy aria-hidden className="size-3" />
        )}
        {state === "done" ? t("copied") : state === "error" ? t("copyFailed") : t("copy")}
      </button>
      <SourceNote source="doi.org" codes={["citation-format"]} howBuilt={t("copyHowBuilt")} />
    </span>
  );
}

/** Every signal a work row with a DOI can carry, in the order the
 * journal works tab and the author page's works table render them:
 * OpenCitations count (no OpenAlex record only), Europe PMC free copy,
 * retraction notice, and the copy button. */
export function WorkSignalLinks({
  doi,
  citationCountOpencitations,
  citationCountSource,
  pmcid,
  retractionNoticeDoi,
}: {
  doi: string | null | undefined;
  citationCountOpencitations: number | null | undefined;
  citationCountSource: string | null | undefined;
  pmcid: string | null | undefined;
  retractionNoticeDoi: string | null | undefined;
}) {
  return (
    <>
      {doi && citationCountSource === "opencitations" && citationCountOpencitations != null && (
        <OpenCitationsCitation count={citationCountOpencitations} />
      )}
      {pmcid && <EuropePmcLink pmcid={pmcid} />}
      {retractionNoticeDoi && <RetractionNotice doi={retractionNoticeDoi} />}
      {doi && <CopyCitationButton doi={doi.replace("https://doi.org/", "")} />}
    </>
  );
}
