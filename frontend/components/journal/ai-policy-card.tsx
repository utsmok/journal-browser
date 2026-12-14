"use client";

import { useTranslations } from "next-intl";

import { CollapsibleCard } from "@/components/collapsible-card";
import { External } from "@/components/journal/shared";
import type { components } from "@/lib/api-types";

type AiPolicy = components["schemas"]["AiPolicyOut"];

export function aiPolicyHasFacts(policy: AiPolicy | null | undefined): boolean {
  if (!policy) return false;
  const bots = [policy.gptbot, policy.ccbot, policy.google_extended, policy.claudebot].filter(
    (verdict) => verdict != null,
  );
  const usage = policy.content_usage.filter((entry) => entry.path == null);
  return (
    bots.length > 0 ||
    usage.length > 0 ||
    policy.rsl_license_url != null ||
    policy.tdm_reservation != null ||
    Boolean(policy.ai_txt_present)
  );
}

/** The journal's (or its publisher platform's) AI-training and
 * text-mining disclosures: robots.txt verdicts for the AI crawlers,
 * the aipref Content-Usage lines, TDMRep, RSL and ai.txt. Rendered
 * only when a probe answered. */
export function AiPolicyCard({ policy }: { policy: AiPolicy }) {
  const t = useTranslations("journals.aiPolicy");
  const bots = (
    [
      ["gptbot", policy.gptbot],
      ["ccbot", policy.ccbot],
      ["google_extended", policy.google_extended],
      ["claudebot", policy.claudebot],
    ] as const
  ).filter(([, verdict]) => verdict != null);
  const blocked = bots.filter(([, verdict]) => verdict === "disallow").map(([bot]) => bot);
  const allowed = bots.filter(([, verdict]) => verdict === "allow").map(([bot]) => bot);
  const usage = policy.content_usage.filter((entry) => entry.path == null);
  if (!aiPolicyHasFacts(policy)) return null;

  return (
    <CollapsibleCard
      id="ai-policy"
      compact
      title={t("title")}
      description={<p className="text-xs text-[var(--muted-foreground)]">{t("description")}</p>}
      contentClassName="space-y-3 text-sm"
    >
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
        {bots.length > 0 && (
          <>
            <dt className="font-semibold">{t("crawlers")}</dt>
            <dd>
              {blocked.length > 0 && (
                <span>
                  <External href={policy.robots_txt_url} className="min-h-0">
                    robots.txt
                  </External>{" "}
                  {t("blocks", { bots: blocked.map((bot) => t(`bot.${bot}`)).join(", ") })}
                </span>
              )}
              {blocked.length > 0 && allowed.length > 0 && "; "}
              {allowed.length > 0 && (
                <span>
                  {blocked.length === 0 && (
                    <>
                      <External href={policy.robots_txt_url} className="min-h-0">
                        robots.txt
                      </External>{" "}
                    </>
                  )}
                  {t("allows", { bots: allowed.map((bot) => t(`bot.${bot}`)).join(", ") })}
                </span>
              )}
              {blocked.length === 0 && allowed.length === 0 && (
                <span>
                  <External href={policy.robots_txt_url} className="min-h-0">
                    robots.txt
                  </External>{" "}
                  {t("noRules")}
                </span>
              )}
            </dd>
          </>
        )}
        {usage.length > 0 && (
          <>
            <dt className="font-semibold">{t("contentUsage")}</dt>
            <dd>
              {usage
                .map((entry) =>
                  Object.entries(entry)
                    .filter(([key]) => key !== "path")
                    .map(([label, value]) => `${label}=${value}`)
                    .join(", "),
                )
                .join("; ")}{" "}
              <External href={policy.robots_txt_url} className="min-h-0">
                robots.txt
              </External>
            </dd>
          </>
        )}
        {policy.tdm_reservation && (
          <>
            <dt className="font-semibold">{t("tdm")}</dt>
            <dd>
              {policy.tdm_reservation === "reserved" ? t("tdmReserved") : t("tdmOpen")}
              {policy.tdm_policy_url && (
                <>
                  <span className="px-1 text-[var(--muted-foreground)]">·</span>
                  <External href={policy.tdm_policy_url} className="min-h-0">
                    {t("tdmPolicy")}
                  </External>
                </>
              )}
              <span className="px-1 text-[var(--muted-foreground)]">·</span>
              <External href={policy.tdmrep_url} className="min-h-0">
                TDMRep
              </External>
            </dd>
          </>
        )}
        {policy.rsl_license_url && (
          <>
            <dt className="font-semibold">{t("rsl")}</dt>
            <dd>
              <External href={policy.rsl_license_url} className="min-h-0">
                {t("rslLicense")}
              </External>
            </dd>
          </>
        )}
        {policy.ai_txt_present && (
          <>
            <dt className="font-semibold">{t("aiTxt")}</dt>
            <dd>
              <External href={policy.ai_txt_url} className="min-h-0">
                ai.txt
              </External>
              {policy.ai_txt_summary && `: ${policy.ai_txt_summary}`}
            </dd>
          </>
        )}
      </dl>
    </CollapsibleCard>
  );
}
