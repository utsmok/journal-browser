"use client";

import { useTranslations } from "next-intl";

import { CollapsibleCard } from "@/components/collapsible-card";
import { External } from "@/components/journal/shared";
import { Hint } from "@/components/ui/hint";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { JournalDetailResponse } from "@/lib/api";

type TrustCheck = JournalDetailResponse["trust_checks"][number];

const CHECK_HINT_KEYS: Record<TrustCheck["check"], string> = {
  doaj: "trust.doajHint",
  hijacked: "trust.hijackedHint",
  issn_portal: "trust.issnHint",
  preservation: "trust.preservationHint",
};

/** The journal's compiled trust checklist (Think-Check-Submit style):
 * one row per check with its answer and source; a check no stored source
 * answers shows Unknown. */
export function TrustChecklistCard({ checks }: { checks: TrustCheck[] }) {
  const t = useTranslations("journals");
  return (
    <CollapsibleCard
      id="trust"
      compact
      title={t("trust.title")}
      description={
        <p className="text-xs text-[var(--muted-foreground)]">{t("trust.description")}</p>
      }
      contentClassName="text-sm"
    >
      <Table>
        <caption className="sr-only">{t("trust.caption")}</caption>
        <TableHeader>
          <TableRow>
            <TableHead>{t("trust.checkCol")}</TableHead>
            <TableHead>{t("trust.answerCol")}</TableHead>
            <TableHead>{t("trust.sourceCol")}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {checks.map((check) => (
            <TableRow key={check.check}>
              <TableCell>
                <Hint content={t(CHECK_HINT_KEYS[check.check])}>
                  <span>{t(`trust.checks.${check.check}`)}</span>
                </Hint>
              </TableCell>
              <TableCell>
                <span
                  className={
                    check.check === "hijacked" && check.state === "yes"
                      ? "font-medium text-red-700 dark:text-red-300"
                      : undefined
                  }
                >
                  {t(`trust.answers.${check.state}`)}
                </span>
                {check.detail && (
                  <div className="mt-0.5 text-xs text-[var(--muted-foreground)]">
                    {check.detail}
                  </div>
                )}
              </TableCell>
              <TableCell>
                {check.url ? <External href={check.url}>{check.source}</External> : check.source}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </CollapsibleCard>
  );
}
