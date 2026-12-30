"use client";

import { useCallback, useEffect, useState } from "react";
import { useTranslations } from "next-intl";

import { Button } from "@/components/ui/button";
import { Hint } from "@/components/ui/hint";
import { useClipboardStatus } from "@/hooks/use-clipboard-status";

/** Clipboard write with transient "Copied" feedback. */
export function CopyButton({
  text,
  label,
  className,
}: {
  text: string;
  label?: string;
  className?: string;
}) {
  const t = useTranslations("admin");
  const { copied, statusMessage, copy } = useClipboardStatus({
    announcement: t("copy.copiedToClipboard"),
    timeoutMs: 1500,
  });
  return (
    <>
      <Button variant="outline" size="sm" className={className} onClick={() => void copy(text)}>
        {copied ? t("copy.copied") : (label ?? t("copy.json"))}
      </Button>
      <span role="status" aria-live="polite" aria-atomic="true" className="sr-only">
        {statusMessage}
      </span>
    </>
  );
}

/** One label/value row in a record drawer; clicking the value copies it. */
export function RecordField({
  label,
  value,
  mono,
  href,
}: {
  label: string;
  value: string | number | boolean | null | undefined;
  mono?: boolean;
  href?: string;
}) {
  const t = useTranslations("admin");
  const display = value === null || value === undefined || value === "" ? "—" : String(value);
  const { statusMessage, copy } = useClipboardStatus({
    announcement: t("copy.fieldCopied", { label }),
    timeoutMs: 1500,
  });
  return (
    <div className="flex items-baseline justify-between gap-3 py-1">
      <dt className="shrink-0 text-xs font-medium uppercase tracking-wide text-muted-foreground">
        {label}
      </dt>
      <dd className={`min-w-0 break-words text-right text-sm ${mono ? "font-mono text-xs" : ""}`}>
        {href ? (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="underline underline-offset-2 hover:text-[var(--primary-text)]"
          >
            {display}
          </a>
        ) : (
          <>
            <Hint content={t("copy.clickToCopy")}>
              <button
                type="button"
                onClick={() => void copy(display)}
                className="max-w-full cursor-pointer break-words rounded-[var(--radius)] text-right transition-colors hover:text-[var(--primary-text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2"
              >
                {display}
              </button>
            </Hint>
            <span role="status" aria-live="polite" aria-atomic="true" className="sr-only">
              {statusMessage}
            </span>
          </>
        )}
      </dd>
    </div>
  );
}

/** Pretty-printed JSON block with a copy button — for evidence/stats payloads. */
export function RecordJson({ label, data }: { label: string; data: unknown }) {
  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between">
        <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</p>
        <CopyButton text={JSON.stringify(data, null, 2)} />
      </div>
      <pre className="max-h-72 overflow-auto rounded-[var(--radius)] border bg-[var(--muted)] p-3 font-mono text-xs leading-relaxed">
        {JSON.stringify(data, null, 2)}
      </pre>
    </div>
  );
}

/** Reviewer name persisted locally; sent along with flips as changed_by. */
export function useReviewer(): [string, (name: string) => void] {
  const [name, setName] = useState("");
  useEffect(() => {
    setName(window.localStorage.getItem("jb-admin-reviewer") ?? "");
  }, []);
  const update = useCallback((value: string) => {
    setName(value);
    if (value) window.localStorage.setItem("jb-admin-reviewer", value);
    else window.localStorage.removeItem("jb-admin-reviewer");
  }, []);
  return [name, update];
}
