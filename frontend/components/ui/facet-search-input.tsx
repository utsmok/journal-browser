import * as React from "react";

import { cn } from "@/lib/utils";

export interface FacetSearchInputProps
  extends Omit<React.ComponentProps<"input">, "type" | "value" | "onChange"> {
  label: string;
  value: string;
  onChange: (value: string) => void;
  containerClassName?: string;
}

/**
 * Compact search input for facet filter sidebars. Requires a localized label
 * rendered as an associated sr-only <label htmlFor> so assistive technologies
 * announce the facet being filtered.
 */
function FacetSearchInput({
  label,
  value,
  onChange,
  id,
  placeholder,
  className,
  containerClassName,
  ...props
}: FacetSearchInputProps) {
  const generatedId = React.useId();
  const inputId = id ?? generatedId;

  return (
    <div className={containerClassName}>
      <label htmlFor={inputId} className="sr-only">
        {label}
      </label>
      <input
        id={inputId}
        type="search"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder ?? label}
        className={cn(
          "w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1 text-xs text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]",
          className,
        )}
        {...props}
      />
    </div>
  );
}

export { FacetSearchInput };
