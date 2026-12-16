"use client";

/**
 * Methods section: the six search methods, each with a one-line hint.
 * Stored on settings.methods; a missing key means the method is on.
 */
import * as React from "react";
import { useTranslations } from "next-intl";

import { Section } from "@/components/mapper/inputs/section";
import { useSettingsPatch } from "@/components/mapper/inputs/use-inputs";
import { useProject } from "@/components/mapper/workspace/project-context";

const METHODS = [
  ["keyword", "methods.keyword", "methods.keywordHint"],
  ["semantic", "methods.semantic", "methods.semanticHint"],
  ["references", "methods.references", "methods.referencesHint"],
  ["citing", "methods.citing", "methods.citingHint"],
  ["related", "methods.related", "methods.relatedHint"],
  ["recommended", "methods.recommended", "methods.recommendedHint"],
] as const;

export function MethodsSection() {
  const t = useTranslations("mapperWorkspace");
  const { project } = useProject();
  const patchSettings = useSettingsPatch();
  const [error, setError] = React.useState(false);

  // A missing key means the method is enabled (backend default).
  const methods = {
    keyword: true,
    semantic: true,
    references: true,
    citing: true,
    related: true,
    recommended: true,
    ...(project.settings?.methods ?? {}),
  } as Record<string, boolean>;

  const toggle = async (key: string) => {
    setError(false);
    try {
      await patchSettings({ methods: { ...methods, [key]: !methods[key] } });
    } catch {
      setError(true);
    }
  };

  return (
    <Section id="inputs-methods" title={t("methods.title")} hint={t("methods.hint")}>
      <div className="space-y-1.5">
        {METHODS.map(([key, label, hint]) => (
          <label key={key} className="block text-sm">
            <span className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                checked={methods[key] !== false}
                onChange={() => void toggle(key)}
              />
              {t(label)}
            </span>
            <span className="block pl-6 text-xs font-normal text-[var(--muted-foreground)]">
              {t(hint)}
            </span>
          </label>
        ))}
      </div>
      {error && (
        <p role="alert" className="mt-1 text-sm text-[var(--destructive)]">
          {t("methods.error")}
        </p>
      )}
    </Section>
  );
}
