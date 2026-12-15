"use client";

import { cn } from "@/lib/utils";

/** Segmented buttons for the matrix metric and the literature-map toggles. */
export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (value: T) => void;
  label: string;
}) {
  return (
    <div
      role="group"
      aria-label={label}
      className="flex rounded-[var(--radius)] border border-[var(--border)] p-0.5"
    >
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={cn(
            "min-h-11 min-w-11 rounded-[calc(var(--radius)-2px)] px-3 py-1.5 text-xs font-medium min-[1024px]:min-h-0",
            value === o.value
              ? "bg-[var(--primary)] text-[var(--primary-foreground)]"
              : "text-[var(--muted-foreground)] hover:bg-[var(--muted)]",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
