import { useTranslations } from "next-intl";

import { ApiError } from "@/lib/mapper/api";

/** Why a search run did not start; nothing without an error. */
export function StartError({ error }: { error: Error | null }) {
  const t = useTranslations("mapperWorkspace");
  if (!error) return null;
  const busy = error instanceof ApiError && error.status === 429;
  return (
    <p role="alert" className="text-xs text-[var(--destructive)]">
      {busy ? t("run.busy") : t("run.notStarted")}
    </p>
  );
}
