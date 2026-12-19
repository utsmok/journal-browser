"use client";

import { useTranslations } from "next-intl";

import { PageHeader } from "@/components/admin/admin-shell";
import { DiscrepanciesPanel } from "@/components/admin/discrepancies-table";
import { OpindxDiscrepanciesPanel } from "@/components/admin/opindx-discrepancies-table";
import { useAdminToken } from "@/lib/admin";

/** Where OpenAlex and DOAJ disagree about a journal, with the text to send
 * each source, plus the Opindx/OpenAlex disagreements. */
export function DiscrepanciesSection({ inst }: { inst: string }) {
  const t = useTranslations("admin");
  const [token, setToken] = useAdminToken();

  return (
    <div className="space-y-6">
      <PageHeader title={t("discrepancies.title")} lede={t("discrepancies.lede")} />
      <DiscrepanciesPanel inst={inst} token={token ?? ""} onUnauthorized={() => setToken(null)} />
      <OpindxDiscrepanciesPanel
        inst={inst}
        token={token ?? ""}
        onUnauthorized={() => setToken(null)}
      />
    </div>
  );
}
