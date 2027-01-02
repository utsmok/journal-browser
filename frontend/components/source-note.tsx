"use client";

import { ExternalLink, Info } from "lucide-react";
import * as React from "react";
import { useTranslations } from "next-intl";

import { InfoTip } from "@/components/ui/hint";
import { useLimitations } from "@/hooks/use-api";
import { cn } from "@/lib/utils";

type SourceNoteProps = {
  /** Data source label, e.g. "OpenAlex". */
  source?: string;
  /** Upstream documentation link for the source itself. */
  url?: string | null;
  /** Caveat codes resolved against /api/v1/meta/limitations. */
  codes?: string[];
  /** Concise plain-language explanation of how this list or metric is built,
   * shown directly inside the info popup. */
  howBuilt?: string;
  className?: string;
};

/**
 * Inline data-provenance marker. Shows the source label; an InfoTip on the
 * marker reveals a concise plain-language explanation of how the data is
 * built (when provided) plus limitation registry entries (scope, hint,
 * severity, url).
 */
export function SourceNote({ source, url, codes, howBuilt, className }: SourceNoteProps) {
  const t = useTranslations("common");
  const { data: limitations } = useLimitations();
  const caveats = (limitations ?? []).filter((l) => codes?.includes(l.code));
  const label = source ?? t("sourceNote.fallbackLabel");
  const hasTooltip = Boolean(howBuilt) || caveats.length > 0 || Boolean(url);

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 align-baseline text-xs text-[var(--muted-foreground)]",
        className,
      )}
    >
      {hasTooltip ? (
        <InfoTip
          label={label}
          content={
            <>
              {howBuilt && (
                <span
                  className={cn(
                    "block",
                    caveats.length > 0 || url
                      ? "mb-2.5 border-b border-[var(--border)] pb-2.5"
                      : "",
                  )}
                >
                  <span className="block font-semibold">{t("sourceNote.howBuiltHeading")}</span>
                  <span className="mt-0.5 block text-[var(--muted-foreground)]">{howBuilt}</span>
                </span>
              )}
              {caveats.length > 0 && (
                <ul className="m-0 list-none space-y-2 p-0">
                  {caveats.map((c) => (
                    <li key={c.code}>
                      <span className="flex items-center gap-1.5">
                        <span className="font-semibold">{c.code}</span>
                        <span
                          className={cn(
                            "rounded-full px-1.5 py-px text-[10px] font-medium uppercase tracking-wide",
                            c.severity === "warning"
                              ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
                              : "bg-[var(--muted)] text-[var(--muted-foreground)]",
                          )}
                        >
                          {c.severity}
                        </span>
                      </span>
                      <p className="mt-0.5 text-[var(--muted-foreground)]">
                        {c.hint} <span className="opacity-70">({c.scope})</span>
                      </p>
                      {c.url && (
                        <a
                          href={c.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          aria-label={t("sourceNote.moreInfoFor", { code: c.code })}
                          className="mt-0.5 inline-flex min-h-11 items-center gap-0.5 text-[var(--primary-text)] underline-offset-2 hover:underline min-[1024px]:min-h-0"
                        >
                          {t("sourceNote.moreInfo")} <ExternalLink aria-hidden className="size-3" />
                        </a>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              {url && (
                <a
                  href={url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="mt-2 flex min-h-11 items-center gap-0.5 border-t border-[var(--border)] pt-2 text-[var(--primary-text)] underline-offset-2 hover:underline min-[1024px]:min-h-0"
                >
                  {url.replace(/^https?:\/\//, "")} <ExternalLink aria-hidden className="size-3" />
                </a>
              )}
            </>
          }
        />
      ) : (
        <Info aria-hidden className="size-3 shrink-0" />
      )}
      <span>{label}</span>
    </span>
  );
}
