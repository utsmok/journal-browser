"use client";

import { useTranslations } from "next-intl";

/** Placeholder; the vocabulary slice replaces this file. */
export default function Stage() {
  const t = useTranslations("mapper");
  return <p className="text-sm text-[var(--muted-foreground)]">{t("workspace.notBuilt")}</p>;
}
