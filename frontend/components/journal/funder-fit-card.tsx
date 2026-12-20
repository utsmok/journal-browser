"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronDown, CircleCheck, CircleHelp, CircleX } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useState } from "react";

import { Badge } from "@/components/ui/badge";
import {
  type ComplianceRouteOut,
  type FunderFitOut,
  fetchJournalCompliance,
  type JournalComplianceResponse,
} from "@/lib/api";
import { formatDate } from "@/lib/format";
import type { FunderPrefs } from "@/lib/funder-prefs";

/** Small card in the green-OA area: how the selected funder's policy
 * judges this journal, with the engine's reasons. Text-only funder
 * policies (fit.status null) show the check-manually note. */
export const FIT_TIER = {
  compliant: {
    Icon: CircleCheck,
    color: "text-emerald-700 dark:text-emerald-400",
    labelKey: "funderFit.compliant",
  },
  check: {
    Icon: CircleHelp,
    color: "text-amber-600 dark:text-amber-400",
    labelKey: "funderFit.check",
  },
  no: {
    Icon: CircleX,
    color: "text-red-700 dark:text-red-400",
    labelKey: "funderFit.notCompliant",
  },
} as const;

const COMPLIANCE_STYLE: Record<
  JournalComplianceResponse["overall_status"],
  {
    Icon: typeof CircleCheck;
    color: string;
    variant: "default" | "muted" | "outline";
    labelKey: string;
  }
> = {
  compliant: {
    Icon: CircleCheck,
    color: "text-emerald-700 dark:text-emerald-400",
    variant: "default",
    labelKey: "funderFit.compliant",
  },
  "non-compliant": {
    Icon: CircleX,
    color: "text-red-700 dark:text-red-400",
    variant: "outline",
    labelKey: "funderFit.notCompliant",
  },
  "cannot tell": {
    Icon: CircleHelp,
    color: "text-amber-600 dark:text-amber-400",
    variant: "muted",
    labelKey: "funderFit.cannotTell",
  },
};

function RouteRow({ route }: { route: ComplianceRouteOut }) {
  const t = useTranslations("journals");
  const style = COMPLIANCE_STYLE[route.status];
  return (
    <div className="rounded border border-[var(--border)] px-3 py-2 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 font-medium">
          <style.Icon aria-hidden className={`size-3.5 ${style.color}`} />
          {route.label}
          {route.retired && (
            <Badge variant="muted" className="text-[10px]">
              {t("funderFit.routeRetired")}
            </Badge>
          )}
        </span>
        <span className={`font-medium ${style.color}`}>{t(style.labelKey)}</span>
      </div>
      <p className="mt-1 text-[var(--muted-foreground)]">{route.reason}</p>
      {route.missing_fact && (
        <p className="mt-0.5 text-amber-700 dark:text-amber-400">
          {t("funderFit.missingFact", { fact: route.missing_fact })}
        </p>
      )}
      {route.author_action && (
        <p className="mt-0.5 text-[var(--foreground)]">
          {t("funderFit.authorAction", { action: route.author_action })}
        </p>
      )}
    </div>
  );
}

/** The Journal Checker Tool's own answer, when it has one for this funder.
 * A second opinion under our verdict; a link to JCT's check appears only
 * when the two disagree. */
function JctLine({ compliance }: { compliance: JournalComplianceResponse }) {
  const t = useTranslations("journals");
  const jct = compliance.jct;
  if (!jct) return null;
  const style = COMPLIANCE_STYLE[jct.verdict];
  const differs = jct.verdict !== compliance.overall_status;
  return (
    <p className="mt-1 text-xs text-[var(--muted-foreground)]">
      {t("funderFit.jctSecondOpinion", {
        verdict: t(style.labelKey),
        date: formatDate(jct.fetched_at),
      })}
      {differs && (
        <>
          {" "}
          <a
            href={jct.url}
            target="_blank"
            rel="noopener noreferrer"
            className="underline decoration-dotted underline-offset-2"
          >
            {t("funderFit.jctVerify")}
          </a>
        </>
      )}
    </p>
  );
}

export function FunderFitCard({
  fit,
  funder,
  inst,
  issnL,
}: {
  fit: FunderFitOut | null;
  funder: NonNullable<FunderPrefs>;
  inst: string;
  issnL?: string;
}) {
  const t = useTranslations("journals");
  const [expanded, setExpanded] = useState(false);
  const tier = fit?.status ? FIT_TIER[fit.status] : null;
  const { data: compliance, isError } = useQuery({
    queryKey: ["journal-compliance", inst, issnL, funder.id],
    queryFn: ({ signal }) => fetchJournalCompliance(inst, issnL ?? "", funder.id, signal),
    enabled: Boolean(issnL),
    staleTime: 5 * 60_000,
  });
  const cStyle = compliance ? COMPLIANCE_STYLE[compliance.overall_status] : null;

  return (
    <div className="rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-4 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        {compliance && cStyle ? (
          // Live verdict replaces the stored fit verdict; the funder name
          // stays as the header.
          <>
            <cStyle.Icon aria-hidden className={`size-5 ${cStyle.color}`} />
            <span className="font-medium">{funder.name}</span>
            <Badge variant={cStyle.variant} className="gap-1">
              <cStyle.Icon aria-hidden className="size-3.5" />
              {t(cStyle.labelKey)}
            </Badge>
          </>
        ) : isError ? (
          // The live check failed: show the stored fit instead.
          <>
            {tier && <tier.Icon aria-hidden className={`size-5 ${tier.color}`} />}
            <span className="font-medium">
              {tier
                ? t("funderFit.withStatus", { funderName: funder.name, status: t(tier.labelKey) })
                : t("funderFit.textOnly", { funderName: funder.name })}
            </span>
          </>
        ) : (
          <span className="font-medium">{funder.name}</span>
        )}
        <Link
          href={`/${inst}/funders/${funder.id}`}
          className="text-xs underline decoration-dotted underline-offset-2"
        >
          {t("funderFit.viewPolicy")}
        </Link>
      </div>
      {compliance ? (
        compliance.reason && (
          <p className="mt-1.5 text-xs text-[var(--muted-foreground)]">{compliance.reason}</p>
        )
      ) : isError ? (
        <ul className="mt-2 list-disc space-y-1 pl-5 text-[var(--muted-foreground)]">
          {(fit?.reasons ?? [t("funderFit.checkManually")]).map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      ) : (
        <p className="mt-1.5 text-xs text-[var(--muted-foreground)]">{t("funderFit.checking")}</p>
      )}
      {compliance && <JctLine compliance={compliance} />}
      {compliance && (
        <div className="mt-3 border-t border-[var(--border)] pt-2">
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            aria-expanded={expanded}
            aria-controls="funder-compliance-routes"
            className="flex items-center gap-1 text-xs font-medium text-[var(--foreground)] hover:underline"
          >
            <ChevronDown
              aria-hidden
              className={`size-3.5 transition-transform ${expanded ? "rotate-180" : ""}`}
            />
            {t("funderFit.complianceRoutes")}
          </button>
          {expanded && (
            <div id="funder-compliance-routes" className="mt-2 space-y-2">
              <div className="grid gap-2 sm:grid-cols-2">
                {compliance.routes.map((route) => (
                  <RouteRow key={route.route} route={route} />
                ))}
              </div>
              {compliance.fallbacks.length > 0 && (
                <div className="space-y-1.5 pt-1">
                  <div className="text-xs font-medium text-[var(--muted-foreground)]">
                    {t("funderFit.fallbacksHeading")}
                  </div>
                  {compliance.fallbacks.map((fb) => (
                    <div
                      key={fb.key}
                      className="rounded border border-dashed border-[var(--border)] px-3 py-2 text-xs"
                    >
                      <div className="flex flex-wrap items-center gap-2 font-medium">
                        <span>{fb.label}</span>
                        {fb.conditional && (
                          <Badge variant="muted" className="text-[10px]">
                            {t("funderFit.conditional")}
                          </Badge>
                        )}
                      </div>
                      <p className="mt-1 text-[var(--muted-foreground)]">{fb.note}</p>
                      {fb.author_action && (
                        <p className="mt-0.5 text-[var(--foreground)]">
                          {t("funderFit.authorAction", { action: fb.author_action })}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
