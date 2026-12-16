"use client";

/**
 * Scope section: year range, publication types, languages, abstract
 * requirement and the retracted filter, stored on project.settings and
 * merged (never dropping the other keys). Saves debounced (600 ms).
 */
import * as React from "react";
import { useTranslations } from "next-intl";

import { Section } from "@/components/mapper/inputs/section";
import { useSettingsPatch } from "@/components/mapper/inputs/use-inputs";
import { useProject } from "@/components/mapper/workspace/project-context";
import type { MapperProject } from "@/lib/mapper/api";

type ScopeState = {
  yearFrom: string;
  yearTo: string;
  types: string[];
  languages: string;
  requireAbstract: boolean;
  excludeRetracted: boolean;
};

/** OpenAlex work types the filter offers. */
const TYPES = [
  ["article", "scope.typeArticle"],
  ["review", "scope.typeReview"],
  ["preprint", "scope.typePreprint"],
  ["book", "scope.typeBook"],
  ["book-chapter", "scope.typeBookChapter"],
  ["dissertation", "scope.typeDissertation"],
  ["report", "scope.typeReport"],
] as const;

function scopeFrom(project: MapperProject): ScopeState {
  const s = project.settings ?? {};
  return {
    yearFrom: s.year_from != null ? String(s.year_from) : "",
    yearTo: s.year_to != null ? String(s.year_to) : "",
    types: Array.isArray(s.types) ? s.types.map(String) : [],
    languages: Array.isArray(s.languages) ? s.languages.map(String).join(", ") : "",
    requireAbstract: s.require_abstract === true,
    excludeRetracted: s.exclude_retracted !== false,
  };
}

export function ScopeSection() {
  const t = useTranslations("mapperWorkspace");
  const { project } = useProject();
  const patchSettings = useSettingsPatch();

  const [scope, setScope] = React.useState<ScopeState>(() => scopeFrom(project));
  const dirtyRef = React.useRef<ScopeState | null>(null);

  React.useEffect(() => {
    // Only edits that differ from the stored settings save.
    const stored = scopeFrom(project);
    const changed =
      scope.yearFrom !== stored.yearFrom ||
      scope.yearTo !== stored.yearTo ||
      scope.languages !== stored.languages ||
      scope.requireAbstract !== stored.requireAbstract ||
      scope.excludeRetracted !== stored.excludeRetracted ||
      scope.types.join(",") !== stored.types.join(",");
    if (changed) dirtyRef.current = scope;
    const timer = setTimeout(async () => {
      const current = dirtyRef.current;
      if (!current) return;
      const yearFrom = Number.parseInt(current.yearFrom, 10);
      const yearTo = Number.parseInt(current.yearTo, 10);
      try {
        await patchSettings({
          year_from: Number.isFinite(yearFrom) ? yearFrom : null,
          year_to: Number.isFinite(yearTo) ? yearTo : null,
          types: current.types,
          languages: current.languages
            .split(",")
            .map((code) => code.trim())
            .filter(Boolean),
          require_abstract: current.requireAbstract,
          exclude_retracted: current.excludeRetracted,
        });
        if (dirtyRef.current === current) dirtyRef.current = null;
      } catch {
        // keep the values; the next change retries the save
      }
    }, 600);
    return () => clearTimeout(timer);
  }, [scope, project, patchSettings]);

  const set = (update: Partial<ScopeState>) => setScope((prev) => ({ ...prev, ...update }));

  const toggleType = (type: string) =>
    set({
      types: scope.types.includes(type)
        ? scope.types.filter((x) => x !== type)
        : [...scope.types, type],
    });

  return (
    <Section id="inputs-scope" title={t("scope.title")} hint={t("scope.hint")}>
      <div className="flex gap-2">
        <label className="text-sm">
          <span className="block text-xs text-[var(--muted-foreground)]">
            {t("scope.yearFrom")}
          </span>
          <input
            type="number"
            value={scope.yearFrom}
            onChange={(e) => set({ yearFrom: e.target.value })}
            className="w-20 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1 text-sm"
          />
        </label>
        <label className="text-sm">
          <span className="block text-xs text-[var(--muted-foreground)]">{t("scope.yearTo")}</span>
          <input
            type="number"
            value={scope.yearTo}
            onChange={(e) => set({ yearTo: e.target.value })}
            className="w-20 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1 text-sm"
          />
        </label>
      </div>
      <fieldset className="mt-2">
        <legend className="text-xs text-[var(--muted-foreground)]">{t("scope.types")}</legend>
        <div className="mt-1 flex flex-wrap gap-1">
          {TYPES.map(([value, label]) => (
            <button
              key={value}
              type="button"
              aria-pressed={scope.types.includes(value)}
              onClick={() => toggleType(value)}
              className={`rounded-full border px-2 py-0.5 text-xs ${
                scope.types.includes(value)
                  ? "border-[var(--primary-text,#334155)] bg-[var(--brand-tint-bg)] text-[var(--foreground)]"
                  : "border-[var(--border)] text-[var(--muted-foreground)] hover:bg-[var(--muted)]"
              }`}
            >
              {t(label)}
            </button>
          ))}
        </div>
      </fieldset>
      <label className="mt-2 block text-sm">
        <span className="block text-xs text-[var(--muted-foreground)]">{t("scope.languages")}</span>
        <input
          type="text"
          value={scope.languages}
          onChange={(e) => set({ languages: e.target.value })}
          placeholder={t("scope.languagesPlaceholder")}
          className="w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-2 py-1 text-sm"
        />
      </label>
      <label className="mt-2 flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={scope.requireAbstract}
          onChange={(e) => set({ requireAbstract: e.target.checked })}
        />
        {t("scope.requireAbstract")}
      </label>
      <label className="mt-1 flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={scope.excludeRetracted}
          onChange={(e) => set({ excludeRetracted: e.target.checked })}
        />
        {t("scope.excludeRetracted")}
      </label>
    </Section>
  );
}
