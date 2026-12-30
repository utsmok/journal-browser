import * as React from "react";

interface FacetSearchInputProps {
  /** Accessible name, rendered as a screen-reader-only label. */
  label: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
}

/** Compact search box above the values of one facet. */
function FacetSearchInput({ label, placeholder, value, onChange }: FacetSearchInputProps) {
  const id = React.useId();

  return (
    <div>
      <label htmlFor={id} className="sr-only">
        {label}
      </label>
      <input
        id={id}
        type="search"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        className="w-full rounded-md border border-[var(--border)] bg-[var(--background)] px-2 py-1 text-xs text-[var(--foreground)] placeholder:text-[var(--muted-foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
      />
    </div>
  );
}

export { FacetSearchInput };
