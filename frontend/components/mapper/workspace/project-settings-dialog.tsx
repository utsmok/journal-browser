"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useTranslations } from "next-intl";
import * as React from "react";

import { Dialog } from "@/components/mapper/workspace/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { getRequest, institutionsRequest } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import type { DirectoryInstitution } from "@/lib/server-fetch";
import { mapperPatch, type MapperProject } from "@/lib/mapper/api";

type SettingsState = {
  institutionCode: string;
  europepmc: boolean;
  pubmed: boolean;
  icite: boolean;
  rxiv: boolean;
  dblp: boolean;
  zenodo: boolean;
  semanticscholar: boolean;
  coreFulltext: boolean;
  freshnessDays: string;
};

/** The extra full-tier sources, in dialog order; `key` is the project
 * settings key and the state field name. */
const EXTRA_SOURCES = [
  { key: "pubmed", label: "settings.pubmed" },
  { key: "icite", label: "settings.icite" },
  { key: "rxiv", label: "settings.rxiv" },
  { key: "dblp", label: "settings.dblp" },
  { key: "zenodo", label: "settings.zenodo" },
  { key: "semanticscholar", label: "settings.semanticscholar" },
] as const;

function settingsFrom(project: MapperProject): SettingsState {
  const settings = project.settings ?? {};
  return {
    institutionCode: project.institution_code ?? "",
    europepmc: settings.europepmc === true,
    pubmed: settings.pubmed === true,
    icite: settings.icite === true,
    rxiv: settings.rxiv === true,
    dblp: settings.dblp === true,
    zenodo: settings.zenodo === true,
    semanticscholar: settings.semanticscholar === true,
    coreFulltext: settings.core_fulltext === true,
    freshnessDays: settings.freshness_days != null ? String(settings.freshness_days) : "",
  };
}

/** Merges the dialog's values into the project settings, dropping the
 * freshness override when empty (the 30-day default applies again). */
export function mergeSettings(
  current: MapperProject["settings"],
  state: SettingsState,
): MapperProject["settings"] {
  const merged: Record<string, unknown> = {
    ...current,
    europepmc: state.europepmc,
    pubmed: state.pubmed,
    icite: state.icite,
    rxiv: state.rxiv,
    dblp: state.dblp,
    zenodo: state.zenodo,
    semanticscholar: state.semanticscholar,
    core_fulltext: state.coreFulltext,
  };
  const days = Number.parseInt(state.freshnessDays, 10);
  if (Number.isFinite(days) && days > 0) {
    merged.freshness_days = days;
  } else {
    delete merged.freshness_days;
  }
  return merged;
}

/**
 * Project settings: the institution (the map's home view and the Pure
 * seeds read it), the Europe PMC opt-in, the extra full-tier sources,
 * the CORE full-text option, and the freshness window. Saves through
 * the project PATCH.
 */
export function ProjectSettingsDialog({
  project,
  open,
  onClose,
}: {
  project: MapperProject;
  open: boolean;
  onClose: () => void;
}) {
  const t = useTranslations("mapper");
  const queryClient = useQueryClient();
  const [state, setState] = React.useState<SettingsState>(() => settingsFrom(project));
  const [saving, setSaving] = React.useState(false);
  const [saved, setSaved] = React.useState(false);
  const [error, setError] = React.useState(false);

  // Mirror the stored settings whenever the dialog shows.
  React.useEffect(() => {
    if (open) {
      setState(settingsFrom(project));
      setSaved(false);
      setError(false);
    }
  }, [open, project]);

  const institutions = useQuery({
    queryKey: qk.institutions(),
    queryFn: ({ signal }) => getRequest<DirectoryInstitution[]>(institutionsRequest(), signal),
    enabled: open,
  });

  const save = async () => {
    setSaving(true);
    setSaved(false);
    setError(false);
    try {
      await mapperPatch(`/projects/${project.id}`, {
        institution_code: state.institutionCode || null,
        settings: mergeSettings(project.settings, state),
      });
      await queryClient.invalidateQueries({ queryKey: ["mapper", "project", project.id] });
      setSaved(true);
    } catch {
      setError(true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} title={t("settings.title")} closeLabel={t("close")}>
      <div className="grid gap-4">
        <label className="grid gap-1 text-sm font-medium">
          {t("settings.institution")}
          <select
            value={state.institutionCode}
            onChange={(event) =>
              setState((value) => ({ ...value, institutionCode: event.target.value }))
            }
            className="h-11 rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-3 text-sm min-[1024px]:h-10"
          >
            <option value="">{t("settings.institutionNone")}</option>
            {(institutions.data ?? []).map((entry) => (
              <option key={entry.code} value={entry.code}>
                {entry.name}
              </option>
            ))}
          </select>
        </label>
        <p className="-mt-3 text-xs text-[var(--muted-foreground)]">
          {t("settings.institutionHint")}
        </p>
        <label className="grid gap-1 text-sm font-medium">
          <span className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              checked={state.europepmc}
              onChange={(event) =>
                setState((value) => ({ ...value, europepmc: event.target.checked }))
              }
            />
            {t("settings.europepmc")}
          </span>
          <span className="text-xs font-normal text-[var(--muted-foreground)]">
            {t("settings.europepmcHint")}
          </span>
        </label>
        <div className="grid gap-2">
          <p className="text-sm font-medium">{t("settings.extraSources")}</p>
          {EXTRA_SOURCES.map(({ key, label }) => (
            <label key={key} className="text-sm font-medium">
              <span className="inline-flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={state[key]}
                  onChange={(event) =>
                    setState((value) => ({ ...value, [key]: event.target.checked }))
                  }
                />
                {t(label)}
              </span>
            </label>
          ))}
          <p className="text-xs font-normal text-[var(--muted-foreground)]">
            {t("settings.extraSourcesHint")}
          </p>
        </div>
        <label className="grid gap-1 text-sm font-medium">
          <span className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              checked={state.coreFulltext}
              onChange={(event) =>
                setState((value) => ({ ...value, coreFulltext: event.target.checked }))
              }
            />
            {t("settings.coreFulltext")}
          </span>
          <span className="text-xs font-normal text-[var(--muted-foreground)]">
            {t("settings.coreFulltextHint")}
          </span>
        </label>
        <label className="grid gap-1 text-sm font-medium">
          {t("settings.freshness")}
          <Input
            type="number"
            min={1}
            value={state.freshnessDays}
            onChange={(event) =>
              setState((value) => ({ ...value, freshnessDays: event.target.value }))
            }
            placeholder="30"
            className="w-32"
          />
          <span className="text-xs font-normal text-[var(--muted-foreground)]">
            {t("settings.freshnessHint")}
          </span>
        </label>
        <div className="flex items-center gap-3">
          <Button type="button" size="sm" onClick={save} disabled={saving}>
            {saving ? t("settings.saving") : t("settings.save")}
          </Button>
          {saved && <p className="text-sm text-[var(--muted-foreground)]">{t("settings.saved")}</p>}
          {error && <p className="text-sm text-[var(--destructive)]">{t("settings.error")}</p>}
        </div>
      </div>
    </Dialog>
  );
}
