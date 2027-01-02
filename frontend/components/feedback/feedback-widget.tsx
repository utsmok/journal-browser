"use client";

import { useQueryClient } from "@tanstack/react-query";
import { MessageSquarePlus, X } from "lucide-react";
import * as React from "react";
import { usePathname } from "next/navigation";

import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { StatusMessage } from "@/components/ui/status-message";
import { Textarea } from "@/components/ui/textarea";
import { useSheetDialog } from "@/hooks/use-sheet-dialog";
import { useTranslations } from "next-intl";

const CATEGORY_VALUES = ["", "bug", "data", "feature", "improvement", "other"] as const;

const CATEGORY_LABEL_KEYS: Record<string, string> = {
  "": "feedback.categoryPlaceholder",
  bug: "feedback.categoryBug",
  data: "feedback.categoryWrongData",
  feature: "feedback.categoryFeature",
  improvement: "feedback.categoryImprovement",
  other: "feedback.categoryOther",
};

const MAX_DUMP_BYTES = 700_000;

type Phase = "idle" | "submitting" | "success" | "error";

/**
 * Snapshot of every TanStack Query cache entry with data, most recent first,
 * so a report carries the exact API responses the reporter saw. Entries past
 * the byte budget are skipped (largest impact: current page stays first).
 */
function buildPageDump(queries: { key: readonly unknown[]; updated: number; data: unknown }[]) {
  const kept: unknown[] = [];
  let budget = MAX_DUMP_BYTES;
  let omitted = 0;
  for (const q of queries) {
    const size = JSON.stringify(q).length;
    if (size > budget) {
      omitted += 1;
      continue;
    }
    budget -= size;
    kept.push(q);
  }
  return {
    url: window.location.href,
    user_agent: navigator.userAgent,
    viewport: `${window.innerWidth}x${window.innerHeight}`,
    submitted_at: new Date().toISOString(),
    queries_omitted_oversize: omitted,
    queries: kept,
  };
}

export function FeedbackWidget() {
  const t = useTranslations("common");
  const queryClient = useQueryClient();
  const pathname = usePathname();
  const [open, setOpen] = React.useState(false);
  const titleRef = React.useRef<HTMLInputElement>(null);
  const descriptionRef = React.useRef<HTMLTextAreaElement>(null);
  const successCloseRef = React.useRef<HTMLButtonElement>(null);
  const [title, setTitle] = React.useState("");
  const [description, setDescription] = React.useState("");
  const [category, setCategory] = React.useState("");
  const [fieldErrors, setFieldErrors] = React.useState<{ title?: string; description?: string }>(
    {},
  );
  const [phase, setPhase] = React.useState<Phase>("idle");
  const triggerRef = React.useRef<HTMLButtonElement>(null);
  const close = React.useCallback(() => {
    setOpen(false);
    setTitle("");
    setDescription("");
    setCategory("");
    setFieldErrors({});
    setPhase("idle");
  }, []);
  const { panelRef } = useSheetDialog({
    open,
    modal: true,
    onClose: close,
    returnFocusTo: triggerRef,
  });

  // The sheet hook moves focus to the close button; the title field is where
  // keyboard users should land on open, and the manual Close button on success.
  React.useEffect(() => {
    if (open) titleRef.current?.focus();
  }, [open]);

  React.useEffect(() => {
    if (open && phase === "success") successCloseRef.current?.focus();
  }, [open, phase]);

  const isAdmin = pathname.split("/")[1] === "admin";

  // Admin operators report data issues through the admin panel itself; the
  // public feedback button would only overlap their tables. Clear the desktop
  // scroll-padding-bottom fallback while on /admin so admin pages do not
  // reserve space for a widget that is not rendered.
  React.useEffect(() => {
    if (!isAdmin) return;
    document.documentElement.style.setProperty("--scroll-pad-bottom", "0px");
    return () => {
      document.documentElement.style.removeProperty("--scroll-pad-bottom");
    };
  }, [isAdmin]);

  if (isAdmin) return null;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (phase === "submitting") return;
    const nextErrors: { title?: string; description?: string } = {};
    if (!title.trim()) nextErrors.title = t("feedback.titleRequired");
    if (!description.trim()) nextErrors.description = t("feedback.descriptionRequired");
    if (nextErrors.title || nextErrors.description) {
      setFieldErrors(nextErrors);
      if (phase === "error") setPhase("idle");
      if (nextErrors.title) titleRef.current?.focus();
      else descriptionRef.current?.focus();
      return;
    }
    setFieldErrors({});
    setPhase("submitting");
    const cache = queryClient
      .getQueryCache()
      .getAll()
      .filter((q) => q.state.data !== undefined)
      .sort((a, b) => (b.state.dataUpdatedAt ?? 0) - (a.state.dataUpdatedAt ?? 0))
      .map((q) => ({ key: q.queryKey, updated: q.state.dataUpdatedAt, data: q.state.data }));
    try {
      const res = await fetch("/api/v1/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: title.trim(),
          description: description.trim(),
          category: category || null,
          page_url: window.location.pathname,
          page_data: buildPageDump(cache),
        }),
      });
      if (!res.ok) throw new Error(`${res.status}`);
      setPhase("success");
    } catch {
      setPhase("error");
    }
  }

  const errorAnnouncement =
    phase === "error"
      ? t("feedback.error")
      : [fieldErrors.title, fieldErrors.description].filter(Boolean).join(" ") || null;

  const field =
    "w-full rounded-[var(--radius)] border border-[var(--input)] bg-[var(--card)] px-3 py-2 text-sm placeholder:text-[var(--muted-foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]";

  return (
    <>
      <div className="mx-auto flex w-full max-w-screen-2xl justify-end px-4 pt-2 pb-[max(1rem,env(safe-area-inset-bottom))] lg:contents">
        <button
          ref={triggerRef}
          type="button"
          onClick={() => setOpen(true)}
          aria-label={t("feedback.reportIssue")}
          aria-haspopup="dialog"
          aria-expanded={open}
          className={`flex size-12 items-center justify-center rounded-full bg-[var(--primary)] text-[var(--primary-foreground)] shadow-lg transition-opacity hover:opacity-90 lg:fixed lg:right-6 lg:bottom-6 lg:z-50 ${
            open ? "pointer-events-none opacity-0" : ""
          }`}
        >
          <MessageSquarePlus className="size-6" aria-hidden="true" />
        </button>
      </div>

      {open && (
        <div
          ref={panelRef}
          role="dialog"
          aria-modal="true"
          aria-label={t("feedback.reportIssue")}
          className="fixed inset-x-4 bottom-4 z-50 max-h-[75dvh] overflow-y-auto rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-4 sm:inset-x-auto sm:bottom-6 sm:right-6 sm:w-96 lg:bottom-24"
        >
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-semibold">{t("feedback.reportIssue")}</h2>
            <button
              type="button"
              onClick={close}
              aria-label={t("feedback.close")}
              className="-mr-2 inline-flex size-11 items-center justify-center rounded-[var(--radius)] text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)] sm:mr-0 sm:size-8"
            >
              <X className="size-4" aria-hidden="true" />
            </button>
          </div>

          <StatusMessage variant="status" className="py-6 text-center text-sm">
            {phase === "success" ? t("feedback.success") : null}
          </StatusMessage>

          {phase === "success" && (
            <div className="flex justify-center pb-2">
              <Button ref={successCloseRef} type="button" size="sm" onClick={close}>
                {t("feedback.close")}
              </Button>
            </div>
          )}

          {phase !== "success" && (
            <form onSubmit={submit} noValidate className="space-y-2.5">
              <FormField label={t("feedback.titleLabel")} required>
                {(fieldProps) => (
                  <>
                    <Input
                      ref={titleRef}
                      {...fieldProps}
                      placeholder={t("feedback.titlePlaceholder")}
                      value={title}
                      maxLength={255}
                      aria-invalid={fieldErrors.title ? "true" : undefined}
                      aria-describedby={fieldErrors.title ? `${fieldProps.id}-error` : undefined}
                      onChange={(e) => {
                        setTitle(e.target.value);
                        if (fieldErrors.title && e.target.value.trim()) {
                          setFieldErrors((prev) => ({ ...prev, title: undefined }));
                        }
                      }}
                      required
                    />
                    {fieldErrors.title && (
                      <p
                        id={`${fieldProps.id}-error`}
                        className="text-xs text-[var(--destructive)]"
                      >
                        {fieldErrors.title}
                      </p>
                    )}
                  </>
                )}
              </FormField>
              <FormField label={t("feedback.categoryLabel")}>
                {(fieldProps) => (
                  <select
                    {...fieldProps}
                    className={field}
                    value={category}
                    onChange={(e) => setCategory(e.target.value)}
                  >
                    {CATEGORY_VALUES.map((c) => (
                      <option key={c} value={c}>
                        {t(CATEGORY_LABEL_KEYS[c])}
                      </option>
                    ))}
                  </select>
                )}
              </FormField>
              <FormField label={t("feedback.descriptionLabel")} required>
                {(fieldProps) => (
                  <>
                    <Textarea
                      ref={descriptionRef}
                      {...fieldProps}
                      className="min-h-24"
                      placeholder={t("feedback.descriptionPlaceholder")}
                      value={description}
                      maxLength={8000}
                      aria-invalid={fieldErrors.description ? "true" : undefined}
                      aria-describedby={
                        fieldErrors.description ? `${fieldProps.id}-error` : undefined
                      }
                      onChange={(e) => {
                        setDescription(e.target.value);
                        if (fieldErrors.description && e.target.value.trim()) {
                          setFieldErrors((prev) => ({ ...prev, description: undefined }));
                        }
                      }}
                      required
                    />
                    {fieldErrors.description && (
                      <p
                        id={`${fieldProps.id}-error`}
                        className="text-xs text-[var(--destructive)]"
                      >
                        {fieldErrors.description}
                      </p>
                    )}
                  </>
                )}
              </FormField>
              <p className="text-xs text-[var(--muted-foreground)]">{t("feedback.privacyNote")}</p>
              <StatusMessage variant="error" className={phase === "error" ? "text-sm" : "sr-only"}>
                {errorAnnouncement}
              </StatusMessage>
              <div className="flex justify-end gap-2">
                <Button type="button" variant="outline" size="sm" onClick={close}>
                  {t("feedback.cancel")}
                </Button>
                <Button type="submit" size="sm" disabled={phase === "submitting"}>
                  {phase === "submitting" ? t("feedback.sending") : t("feedback.send")}
                </Button>
              </div>
            </form>
          )}
        </div>
      )}
    </>
  );
}
