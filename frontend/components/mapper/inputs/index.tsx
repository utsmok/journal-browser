"use client";

/**
 * Left panel of the Results tab: question, seed papers, search terms,
 * scope, methods, and the sticky footer with the price and the Update
 * results button. A first-time project shows a three-step guide in
 * place of the refinement sections.
 */

import { InputsFooter } from "@/components/mapper/inputs/footer";
import { MethodsSection } from "@/components/mapper/inputs/methods";
import { QuestionSection } from "@/components/mapper/inputs/question";
import { ScopeSection } from "@/components/mapper/inputs/scope";
import { SeedsSection } from "@/components/mapper/inputs/seeds";
import { TermsSection } from "@/components/mapper/inputs/terms";
import { useProject } from "@/components/mapper/workspace/project-context";
import { isEmptyTree, readTree } from "@/lib/mapper/query-tree";
import { useResultsView } from "@/lib/mapper/results";
import { useTranslations } from "next-intl";

export function InputsPanel({ onEditSearchString }: { onEditSearchString: () => void }) {
  const { project, papers } = useProject();
  const { data } = useResultsView();

  const seeds = papers.filter((p) => p.state === "core");
  const firstTime =
    project.brief.trim() === "" &&
    seeds.length === 0 &&
    isEmptyTree(readTree(project.query_tree)) &&
    // Only when the results query answered and no run exists yet, so a
    // project with runs never flashes the guide during the first fetch.
    data !== undefined &&
    data.run.status === "idle";

  return (
    <div className="flex w-80 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--card)]">
      <div className="min-h-0 flex-1 overflow-y-auto">
        {firstTime && <FirstTimeGuide />}
        <QuestionSection />
        <SeedsSection />
        <TermsSection onEditFull={onEditSearchString} />
        {!firstTime && (
          <>
            <ScopeSection />
            <MethodsSection />
          </>
        )}
      </div>
      <InputsFooter />
    </div>
  );
}

function FirstTimeGuide() {
  const t = useTranslations("mapperWorkspace");
  const steps = [t("guide.step1"), t("guide.step2"), t("guide.step3")];
  return (
    <section aria-labelledby="inputs-guide" className="border-b border-[var(--border)] px-3 py-3">
      <h2 id="inputs-guide" className="text-sm font-semibold">
        {t("guide.title")}
      </h2>
      <ol className="mt-1 list-decimal space-y-0.5 pl-4 text-sm text-[var(--muted-foreground)]">
        {steps.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
    </section>
  );
}
