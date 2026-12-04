"use client";

import { useTranslations } from "next-intl";
import Link from "next/link";

import { SourceNote } from "@/components/source-note";
import { useInstitution } from "@/hooks/use-institution";

const OPENALEX_URL = "https://docs.openalex.org/about-the-data/works";
const PURE_URL = "https://www.elsevier.com/products/pure";
const OPENACCESS_NL_URL = "https://openaccess.nl";

/** Where the cited data comes from and how it is built: OpenAlex for the
 * cited works and their publisher lineage, Pure for the citing works, the
 * library budget list and the EZproxy platform list for read access, and
 * openaccess.nl and JCT/ESAC for the publishing deals. The last link
 * opens the methodology page. */
export function CitedSources() {
  const t = useTranslations("cited");
  const tc = useTranslations("common");
  const inst = useInstitution();
  const linkClass = "text-[var(--primary-text)] underline-offset-4 hover:underline";
  return (
    <section aria-labelledby="cited-sources-title">
      <h2 id="cited-sources-title" className="text-base font-semibold">
        {t("sources.title")}
      </h2>
      <div className="mt-2 flex flex-wrap items-center gap-x-6 gap-y-2">
        <SourceNote
          source={t("sources.openalex")}
          url={OPENALEX_URL}
          codes={["openalex-oa-status", "ror-match"]}
        />
        <SourceNote source={t("sources.pure")} url={PURE_URL} codes={["pure-canon-primary"]} />
        <SourceNote source={t("sources.readRegister")} />
        <SourceNote
          source={t("sources.deals")}
          url={OPENACCESS_NL_URL}
          codes={["jct-coverage", "openaccess-nl-prose", "issn-mapping"]}
        />
      </div>
      <p className="mt-3 max-w-prose text-sm text-[var(--muted-foreground)]">
        {tc("sourceNote.explain.cited")}
      </p>
      <Link
        href={`/${inst}/docs/cited-works`}
        className={`mt-2 inline-flex min-h-11 items-center text-sm ${linkClass} min-[1024px]:min-h-0`}
      >
        {t("methodology")}
      </Link>
    </section>
  );
}
