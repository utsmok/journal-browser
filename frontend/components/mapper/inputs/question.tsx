"use client";

/** Question section: the brief textarea, debounced PATCH (700 ms) to
 * project.brief, the way the old seeds stage saved it. */
import * as React from "react";
import { useTranslations } from "next-intl";
import { useQueryClient } from "@tanstack/react-query";

import { useProject } from "@/components/mapper/workspace/project-context";
import { mapperPatch } from "@/lib/mapper/api";
import { resultsKey } from "@/lib/mapper/results";
import { Section } from "@/components/mapper/inputs/section";

export function QuestionSection() {
  const t = useTranslations("mapperWorkspace");
  const { project } = useProject();
  const projectId = project.id;
  const queryClient = useQueryClient();

  const [brief, setBrief] = React.useState(project.brief);
  const briefDirtyRef = React.useRef<string | null>(null);
  React.useEffect(() => {
    if (brief !== project.brief) briefDirtyRef.current = brief;
    const timer = setTimeout(async () => {
      const current = briefDirtyRef.current;
      if (current === null || current === project.brief) return;
      try {
        await mapperPatch(`/projects/${projectId}`, { brief: current });
        if (briefDirtyRef.current === current) briefDirtyRef.current = null;
        void queryClient.invalidateQueries({ queryKey: ["mapper", "project", projectId] });
        void queryClient.invalidateQueries({ queryKey: resultsKey(projectId) });
      } catch {
        // keep the text; the next edit retries the save
      }
    }, 700);
    return () => clearTimeout(timer);
  }, [brief, projectId, project.brief, queryClient]);

  return (
    <Section id="inputs-question" title={t("question.title")} hint={t("question.hint")}>
      <textarea
        aria-labelledby="inputs-question"
        value={brief}
        onChange={(e) => setBrief(e.target.value)}
        rows={4}
        className="w-full rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-2 text-sm"
        placeholder={t("question.placeholder")}
      />
    </Section>
  );
}
