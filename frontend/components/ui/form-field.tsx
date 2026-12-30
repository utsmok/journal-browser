import * as React from "react";

import { cn } from "@/lib/utils";

export interface FormFieldControlProps {
  id: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean;
}

export interface FormFieldProps {
  label: React.ReactNode;
  id?: string;
  srOnlyLabel?: boolean;
  required?: boolean;
  hint?: React.ReactNode;
  error?: React.ReactNode;
  className?: string;
  labelClassName?: string;
  children: (props: FormFieldControlProps) => React.ReactNode;
}

function hasContent(value: React.ReactNode): boolean {
  return value !== undefined && value !== null && value !== false && value !== "";
}

/**
 * Accessible form field wrapper: generates a unique ID with React.useId(),
 * associates an explicit <label htmlFor> with the control, and links helper
 * or error text via aria-describedby.
 */
function FormField({
  label,
  id,
  srOnlyLabel = false,
  required = false,
  hint,
  error,
  className,
  labelClassName,
  children,
}: FormFieldProps) {
  const generatedId = React.useId();
  const controlId = id ?? generatedId;
  const hintVisible = hasContent(hint);
  const errorVisible = hasContent(error);
  const hintId = hintVisible ? `${controlId}-hint` : undefined;
  const errorId = errorVisible ? `${controlId}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(" ") || undefined;

  return (
    <div className={cn(srOnlyLabel ? undefined : "space-y-1", className)}>
      {srOnlyLabel ? (
        <label htmlFor={controlId} className={cn("sr-only", labelClassName)}>
          {label}
        </label>
      ) : (
        <div className="flex items-baseline gap-1">
          <label
            htmlFor={controlId}
            className={cn("text-xs font-medium text-[var(--foreground)]", labelClassName)}
          >
            {label}
          </label>
          {required && (
            <span aria-hidden="true" className="text-xs text-[var(--destructive)]">
              *
            </span>
          )}
        </div>
      )}
      {children({
        id: controlId,
        "aria-describedby": describedBy,
        "aria-invalid": errorVisible ? true : undefined,
      })}
      {hintVisible && (
        <p id={hintId} className="text-xs text-[var(--muted-foreground)]">
          {hint}
        </p>
      )}
      {errorVisible && (
        <p id={errorId} role="alert" className="text-xs text-[var(--destructive)]">
          {error}
        </p>
      )}
    </div>
  );
}

export { FormField };
