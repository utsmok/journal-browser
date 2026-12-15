"use client";

import { useTranslations } from "next-intl";

import { useProject } from "@/components/mapper/workspace/project-context";

/** Placeholder inspector: shows what is selected. The explorer slice
 * replaces this file with paper, term, and clause details. */
export default function Inspector() {
  const t = useTranslations("mapper");
  const { selected } = useProject();
  if (!selected) {
    return (
      <p className="text-sm text-[var(--muted-foreground)]">{t("workspace.inspectorEmpty")}</p>
    );
  }
  return (
    <p className="text-sm text-[var(--muted-foreground)]">
      {t(`workspace.selectedKind.${selected.kind}`)}{" "}
      <span className="font-medium text-[var(--foreground)]">{selected.id}</span>
    </p>
  );
}
