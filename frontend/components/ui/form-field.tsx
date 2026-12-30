import * as React from "react";

import { cn } from "@/lib/utils";

interface FormFieldProps {
  label: React.ReactNode;
  srOnlyLabel?: boolean;
  /** Shows the asterisk; the control still needs its own `required`. */
  required?: boolean;
  className?: string;
  children: (props: { id: string }) => React.ReactNode;
}

/** A control with its `<label htmlFor>`, linked by a generated id. */
function FormField({
  label,
  srOnlyLabel = false,
  required = false,
  className,
  children,
}: FormFieldProps) {
  const id = React.useId();

  return (
    <div className={cn(srOnlyLabel ? undefined : "space-y-1", className)}>
      {srOnlyLabel ? (
        <label htmlFor={id} className="sr-only">
          {label}
        </label>
      ) : (
        <div className="flex items-baseline gap-1">
          <label htmlFor={id} className="text-xs font-medium text-[var(--foreground)]">
            {label}
          </label>
          {required && (
            <span aria-hidden="true" className="text-xs text-[var(--destructive)]">
              *
            </span>
          )}
        </div>
      )}
      {children({ id })}
    </div>
  );
}

export { FormField };
