"use client";

import * as React from "react";

/** One input-panel section: heading, the one-line explanation of how
 * the input feeds the search, then the controls. */
export function Section({
  id,
  title,
  hint,
  action,
  children,
}: {
  id: string;
  title: string;
  hint: string;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="border-b border-[var(--border)] px-3 py-3">
      <div className="flex items-center justify-between gap-2">
        <h2 id={id} className="text-sm font-semibold">
          {title}
        </h2>
        {action}
      </div>
      <p className="mt-0.5 text-xs text-[var(--muted-foreground)]">{hint}</p>
      <div className="mt-2">{children}</div>
    </section>
  );
}
