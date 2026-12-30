"use client";

import { X } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { toBibtex } from "@/components/mapper/map/downloads";
import type { LitFilter, Method, PanelState, Paper, Target } from "@/components/mapper/map/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useClipboardStatus } from "@/hooks/use-clipboard-status";
import { formatInt } from "@/lib/format";
import { cn } from "@/lib/utils";

const paperHref = (paper: Paper) =>
  paper.doi ? `https://doi.org/${paper.doi}` : `https://openalex.org/${paper.id}`;

function metaLine(paper: Paper): string {
  return [paper.year, paper.venue, `${formatInt(paper.cites)} citations`]
    .filter(Boolean)
    .join(" · ");
}

function Chips({ ids, labels }: { ids: string[]; labels: Map<string, string> }) {
  if (ids.length === 0) return null;
  return (
    <span className="flex flex-wrap gap-1">
      {ids.map((id) => (
        <span
          key={id}
          className="rounded-full bg-[var(--muted)] px-2 py-0.5 text-[11px] text-[var(--muted-foreground)]"
        >
          {labels.get(id) ?? id}
        </span>
      ))}
    </span>
  );
}

function PaperRow({
  paper,
  methodLabels,
  targetLabels,
  onInspect,
}: {
  paper: Paper;
  methodLabels: Map<string, string>;
  targetLabels: Map<string, string>;
  onInspect?: (paper: Paper) => void;
}) {
  return (
    <li className="border-t border-[var(--border)] py-3 first:border-t-0 first:pt-0">
      <a
        href={paperHref(paper)}
        target="_blank"
        rel="noreferrer"
        className="text-sm font-medium text-[var(--primary-text)] underline-offset-2 hover:underline"
      >
        {paper.title}
      </a>
      <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">{metaLine(paper)}</p>
      {paper.authors && (
        <p className="mt-0.5 truncate text-xs text-[var(--muted-foreground)]" title={paper.authors}>
          {paper.authors}
        </p>
      )}
      {paper.inst && (
        <p className="mt-1 flex flex-wrap items-center gap-2">
          <Badge>Home</Badge>
          {paper.instPeople.length > 0 && (
            <span className="text-xs text-[var(--muted-foreground)]">
              {paper.instPeople.join(", ")}
            </span>
          )}
        </p>
      )}
      <div className="mt-1.5 flex flex-col items-start gap-1">
        <Chips ids={paper.methods} labels={methodLabels} />
        <Chips ids={paper.targets} labels={targetLabels} />
      </div>
      {onInspect && (
        <div className="mt-1.5 flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={() => onInspect(paper)}
            className="cursor-pointer text-xs font-medium text-[var(--primary-text)] underline-offset-2 hover:underline"
          >
            Citation links
          </button>
        </div>
      )}
      {paper.abstract && (
        <details className="mt-1.5">
          <summary className="cursor-pointer text-xs text-[var(--primary-text)]">Abstract</summary>
          <p className="mt-1 text-xs leading-relaxed text-[var(--muted-foreground)]">
            {paper.abstract}
          </p>
        </details>
      )}
    </li>
  );
}

function RefList({
  title,
  papers,
  onOpenPaper,
}: {
  title: string;
  papers: Paper[];
  onOpenPaper: (paper: Paper) => void;
}) {
  if (papers.length === 0) return null;
  return (
    <section className="mt-4">
      <h3 className="text-xs font-semibold">{title}</h3>
      <ul className="mt-1 space-y-1">
        {papers.map((p) => (
          <li key={p.id}>
            <button
              type="button"
              onClick={() => onOpenPaper(p)}
              className="cursor-pointer text-left text-xs text-[var(--primary-text)] underline-offset-2 hover:underline"
            >
              {p.title} ({p.year})
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Side drawer with the papers behind a cell, probe or institution group,
 * or the details of one paper with its citation links in the map.
 * Non-modal: the page stays interactive while it is open. */
export function PaperPanel({
  state,
  methods,
  targets,
  allPapersById,
  onClose,
  onOpenPaper,
  onFilterMap,
  onDismissGap,
}: {
  state: PanelState | null;
  methods: Method[];
  targets: Target[];
  allPapersById: Map<string, Paper>;
  onClose: () => void;
  onOpenPaper: (paper: Paper) => void;
  onFilterMap: (filter: LitFilter) => void;
  onDismissGap?: (cellKey: string, dismissed: boolean) => void;
}) {
  const t = useTranslations("mapper");
  const ref = React.useRef<HTMLDialogElement>(null);
  const closeRef = React.useRef<HTMLButtonElement>(null);
  const headingId = React.useId();
  const open = state !== null;
  const { copied, statusMessage, copy, reset } = useClipboardStatus({
    announcement: t("panel.copiedBibtexStatus"),
    timeoutMs: 1800,
  });

  React.useEffect(() => {
    reset();
  }, [state, reset]);

  React.useEffect(() => {
    const el = ref.current;
    if (!open || !el) return;
    const opener = document.activeElement as HTMLElement | null;
    el.show();
    closeRef.current?.focus();
    return () => {
      // The page stays usable beside the panel, so only take focus back when
      // it has not moved elsewhere.
      const active = document.activeElement;
      const focusWasInside = active === document.body || el.contains(active);
      el.close();
      if (focusWasInside && opener?.isConnected) opener.focus();
    };
  }, [open]);

  React.useEffect(() => {
    if (!open) return;
    // Non-modal dialogs get no Escape handling from the browser.
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const methodLabels = React.useMemo(
    () => new Map(methods.map((m) => [m.id, m.label] as const)),
    [methods],
  );
  const targetLabels = React.useMemo(
    () => new Map(targets.map((t) => [t.id, t.label] as const)),
    [targets],
  );

  // The works most of the list builds on: shared in-map references.
  const priorWorks = React.useMemo(() => {
    if (!state || state.mode !== "papers" || state.papers.length === 0) return [];
    const inList = new Set(state.papers.map((p) => p.id));
    const refCounts = new Map<string, number>();
    for (const p of state.papers) {
      for (const rid of p.refs) {
        if (!inList.has(rid)) {
          refCounts.set(rid, (refCounts.get(rid) ?? 0) + 1);
        }
      }
    }
    return [...refCounts.entries()]
      .sort((a, b) => b[1] - a[1])
      .slice(0, 5)
      .flatMap(([id, count]) => {
        const paper = allPapersById.get(id);
        return paper ? [{ paper, count }] : [];
      });
  }, [state, allPapersById]);

  const copyBibtex = () => {
    if (!state) return;
    const list = state.mode === "paper" ? [state.paper] : state.papers;
    void copy(toBibtex(list));
  };

  const cellKey = state && state.mode === "papers" ? state.cellKey : undefined;

  return (
    <dialog
      ref={ref}
      aria-labelledby={headingId}
      className={cn(
        "fixed z-50 m-0 overscroll-contain border border-[var(--border)] bg-[var(--card)] text-[var(--foreground)] shadow-xl inset-x-0 bottom-0 top-auto h-[85dvh] max-h-[85dvh] w-full rounded-t-[var(--radius)] print:hidden min-[1024px]:inset-x-auto min-[1024px]:bottom-0 min-[1024px]:right-0 min-[1024px]:top-0 min-[1024px]:h-full min-[1024px]:max-h-full min-[1024px]:w-[440px] min-[1024px]:rounded-t-none min-[1024px]:rounded-l-[var(--radius)]",
        open ? "flex flex-col" : "hidden",
      )}
    >
      <span role="status" aria-live="polite" aria-atomic="true" className="sr-only">
        {statusMessage}
      </span>
      {state && (
        <>
          <div className="flex items-start justify-between gap-3 border-b border-[var(--border)] p-4">
            <div className="min-w-0">
              <h2 id={headingId} className="text-sm font-semibold leading-snug">
                {state.mode === "papers" ? state.title : state.paper.title}
              </h2>
              {"counts" in state && state.counts && (
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">{state.counts}</p>
              )}
              {"note" in state && state.note && (
                <p className="mt-1 text-xs text-[var(--muted-foreground)]">{state.note}</p>
              )}
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {state.mode === "papers" && state.filterHint && (
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 px-2 text-xs"
                    onClick={() => onFilterMap(state.filterHint!)}
                  >
                    Filter literature map
                  </Button>
                )}
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  onClick={copyBibtex}
                >
                  {copied ? t("panel.copiedBibtex") : t("panel.copyBibtex")}
                </Button>
              </div>
              {cellKey && onDismissGap && (
                <DismissToggle cellKey={cellKey} onDismissGap={onDismissGap} />
              )}
            </div>
            <Button
              ref={closeRef}
              variant="ghost"
              size="icon"
              onClick={onClose}
              aria-label={t("close")}
              className="shrink-0"
            >
              <X className="size-4" aria-hidden />
            </Button>
          </div>
          <div className="flex-1 overflow-y-auto overscroll-contain p-4">
            {state.mode === "papers" && (
              <>
                {state.openalexUrl && (
                  <p className="mb-3">
                    <a
                      href={state.openalexUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="text-xs text-[var(--primary-text)] underline-offset-2 hover:underline"
                    >
                      Open the full search in OpenAlex
                    </a>
                  </p>
                )}
                {priorWorks.length > 0 && (
                  <div className="mb-4 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--muted)]/40 p-3">
                    <p className="text-xs font-semibold">Foundational prior works in this map</p>
                    <ul className="mt-1.5 space-y-1">
                      {priorWorks.map(({ paper, count }) => (
                        <li key={paper.id} className="text-xs">
                          <button
                            type="button"
                            onClick={() => onOpenPaper(paper)}
                            className="cursor-pointer text-left text-[var(--primary-text)] underline-offset-2 hover:underline"
                          >
                            {paper.title} ({paper.year})
                          </button>{" "}
                          <span className="text-[var(--muted-foreground)]">
                            · cited by {count} in list
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                <p className="mb-2 text-xs text-[var(--muted-foreground)]">
                  {formatInt(state.papers.length)} papers shown
                </p>
                <ul>
                  {state.papers.map((p) => (
                    <PaperRow
                      key={p.id}
                      paper={p}
                      methodLabels={methodLabels}
                      targetLabels={targetLabels}
                      onInspect={onOpenPaper}
                    />
                  ))}
                </ul>
              </>
            )}
            {state.mode === "paper" && (
              <div>
                <ul>
                  <PaperRow
                    paper={state.paper}
                    methodLabels={methodLabels}
                    targetLabels={targetLabels}
                  />
                </ul>
                <RefList
                  title={`Cites in this map (${state.cites.length})`}
                  papers={state.cites}
                  onOpenPaper={onOpenPaper}
                />
                <RefList
                  title={`Cited by in this map (${state.citedBy.length})`}
                  papers={state.citedBy}
                  onOpenPaper={onOpenPaper}
                />
              </div>
            )}
          </div>
        </>
      )}
    </dialog>
  );
}

function DismissToggle({
  cellKey,
  onDismissGap,
}: {
  cellKey: string;
  onDismissGap: (cellKey: string, dismissed: boolean) => void;
}) {
  return (
    <label className="mt-2 flex cursor-pointer items-center gap-2 text-xs text-[var(--muted-foreground)]">
      <input
        type="checkbox"
        onChange={(e) => onDismissGap(cellKey, e.target.checked)}
        className="size-4 accent-[var(--primary)]"
      />
      Dismiss this gap from the matrix
    </label>
  );
}
