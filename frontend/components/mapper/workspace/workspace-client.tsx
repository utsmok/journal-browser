"use client";

import Link from "next/link";
import { useTranslations } from "next-intl";
import { useQuery } from "@tanstack/react-query";

import { WorkspaceShell } from "@/components/mapper/workspace/workspace-shell";
import { ProjectProvider } from "@/components/mapper/workspace/project-context";
import { buttonVariants } from "@/components/ui/button";
import { ApiError, mapperGet, type MapperPaper, type MapperProject } from "@/lib/mapper/api";

/** Client shell of /mapper/p/[project]: loads the project and its papers,
 * then hands them to the workspace context. */
export function WorkspaceClient({ projectId }: { projectId: string }) {
  const t = useTranslations("mapper");
  const project = useQuery({
    queryKey: ["mapper", "project", projectId],
    queryFn: () => mapperGet<MapperProject>(`/projects/${projectId}`),
    retry: false,
  });
  const papers = useQuery({
    queryKey: ["mapper", "project", projectId, "papers"],
    queryFn: () => mapperGet<MapperPaper[]>(`/projects/${projectId}/papers`),
    enabled: project.isSuccess,
  });

  if (project.isPending) {
    return <p className="p-4 text-sm text-[var(--muted-foreground)]">…</p>;
  }
  if (project.isError) {
    const missing = project.error instanceof ApiError && project.error.status === 404;
    return (
      <div className="m-auto max-w-md px-4 text-center">
        <h1 className="text-xl font-bold">
          {missing ? t("projects.missing") : t("projects.loadError")}
        </h1>
        <Link href="/mapper" className={buttonVariants({ variant: "outline", className: "mt-4" })}>
          {t("projects.back")}
        </Link>
      </div>
    );
  }
  return (
    <ProjectProvider project={project.data} papers={papers.data ?? []}>
      <WorkspaceShell />
    </ProjectProvider>
  );
}
