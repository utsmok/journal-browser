"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";
import * as React from "react";

import { openMapperKeysDialog, mapperPost, type MapperProject } from "@/lib/mapper/api";
import { referredInstitution } from "@/lib/mapper/refer";
import { getRequest, institutionsRequest } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import type { DirectoryInstitution } from "@/lib/server-fetch";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

type StoredProject = { id: string; name: string; updated_at: string };

const LIST_KEY = "jb-mapper-projects";

function readList(): StoredProject[] {
  try {
    return JSON.parse(window.localStorage.getItem(LIST_KEY) ?? "[]") as StoredProject[];
  } catch {
    return [];
  }
}

function saveList(projects: StoredProject[]): void {
  window.localStorage.setItem(LIST_KEY, JSON.stringify(projects));
}

/** /mapper: the projects this browser remembers (the API has no listing
 * endpoint by design), the create form, and the keys dialog entry. */
export function ProjectList() {
  const t = useTranslations("mapper");
  const router = useRouter();
  const [projects, setProjects] = React.useState<StoredProject[]>([]);
  const [name, setName] = React.useState("");
  const [brief, setBrief] = React.useState("");
  const [institution, setInstitution] = React.useState("");
  const [creating, setCreating] = React.useState(false);
  const [createError, setCreateError] = React.useState(false);

  React.useEffect(() => setProjects(readList()), []);

  const institutions = useQuery({
    queryKey: qk.institutions(),
    queryFn: ({ signal }) => getRequest<DirectoryInstitution[]>(institutionsRequest(), signal),
  });

  // A new project defaults to the institution of the page the user came
  // from (?inst=…, or the referrer's institution path); applied once,
  // before the user picks one themselves.
  const appliedRef = React.useRef(false);
  React.useEffect(() => {
    if (appliedRef.current || !institutions.isSuccess) return;
    const codes = (institutions.data ?? []).map((entry) => entry.code);
    const referred = referredInstitution(window.location.search, document.referrer, codes);
    if (referred) {
      appliedRef.current = true;
      setInstitution(referred);
    }
  }, [institutions.isSuccess, institutions.data]);

  const create = async (event: React.FormEvent) => {
    event.preventDefault();
    setCreating(true);
    setCreateError(false);
    try {
      const project = await mapperPost<MapperProject>("/projects", {
        name,
        brief,
        institution_code: institution || null,
      });
      const upserted = [
        { id: project.id, name: project.name, updated_at: project.updated_at },
        ...readList().filter((entry) => entry.id !== project.id),
      ];
      saveList(upserted);
      router.push(`/mapper/p/${project.id}`);
    } catch {
      setCreateError(true);
      setCreating(false);
    }
  };

  const remove = (id: string) => {
    setProjects(readList().filter((entry) => entry.id !== id));
    saveList(readList().filter((entry) => entry.id !== id));
  };

  return (
    <div className="mx-auto w-full max-w-xl px-4 py-6">
      <h1 className="font-heading text-2xl font-bold">{t("projects.heading")}</h1>
      <p className="mt-1 max-w-prose text-sm text-[var(--muted-foreground)]">
        {t("projects.intro")}
      </p>

      <section className="mt-6">
        <h2 className="text-base font-semibold">{t("projects.listHeading")}</h2>
        {projects.length === 0 ? (
          <p className="mt-2 text-sm text-[var(--muted-foreground)]">{t("projects.empty")}</p>
        ) : (
          <ul className="mt-2 divide-y divide-[var(--border)] rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)]">
            {projects.map((project) => (
              <li key={project.id} className="flex items-center gap-2 px-3 py-2">
                <Link
                  href={`/mapper/p/${project.id}`}
                  className="min-w-0 flex-1 truncate text-sm font-medium underline-offset-4 hover:underline"
                >
                  {project.name}
                </Link>
                <button
                  type="button"
                  onClick={() => remove(project.id)}
                  aria-label={t("projects.remove", { name: project.name })}
                  className="rounded-[var(--radius)] px-2 py-1 text-xs text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
                >
                  {t("projects.removeShort")}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <form onSubmit={create} className="mt-8 grid gap-3">
        <h2 className="text-base font-semibold">{t("projects.createHeading")}</h2>
        <label className="grid gap-1 text-sm font-medium">
          {t("projects.name")}
          <Input
            value={name}
            onChange={(event) => setName(event.target.value)}
            required
            placeholder={t("projects.namePlaceholder")}
          />
        </label>
        <label className="grid gap-1 text-sm font-medium">
          {t("projects.brief")}
          <textarea
            value={brief}
            onChange={(event) => setBrief(event.target.value)}
            required
            placeholder={t("projects.briefPlaceholder")}
            rows={4}
            className="flex w-full rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-3 py-2 text-sm placeholder:text-[var(--muted-foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          />
        </label>
        <label className="grid gap-1 text-sm font-medium">
          {t("projects.institution")}
          <select
            value={institution}
            onChange={(event) => setInstitution(event.target.value)}
            className="h-11 rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-3 text-sm min-[1024px]:h-10"
          >
            <option value="">{t("projects.institutionOptional")}</option>
            {(institutions.data ?? []).map((entry) => (
              <option key={entry.code} value={entry.code}>
                {entry.name}
              </option>
            ))}
          </select>
        </label>
        <p className="-mt-2 text-xs text-[var(--muted-foreground)]">
          {t("projects.institutionHint")}
        </p>
        <div className="flex items-center gap-3">
          <Button type="submit" size="sm" disabled={creating || !name || !brief}>
            {creating ? t("projects.creating") : t("projects.create")}
          </Button>
          <Button type="button" size="sm" variant="outline" onClick={() => openMapperKeysDialog()}>
            {t("workspace.keys")}
          </Button>
          {createError && (
            <p className="text-sm text-[var(--destructive)]">{t("projects.createError")}</p>
          )}
        </div>
      </form>
    </div>
  );
}
