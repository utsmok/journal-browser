import * as React from "react";

import { cn } from "@/lib/utils";

export interface StatusMessageProps extends React.ComponentProps<"div"> {
  variant?: "status" | "error";
}

function hasContent(value: React.ReactNode): boolean {
  return value !== undefined && value !== null && value !== false && value !== "";
}

/**
 * Live-region status/error announcer. Keeps the container mounted in the DOM
 * even when empty (using sr-only so it has zero visual footprint) so screen
 * readers reliably announce text inserted later without moving focus.
 */
function StatusMessage({ variant = "status", className, children, ...props }: StatusMessageProps) {
  const visible = hasContent(children);
  const isError = variant === "error";

  return (
    <div
      role={isError ? "alert" : "status"}
      aria-live={isError ? undefined : "polite"}
      aria-atomic="true"
      className={
        visible
          ? cn(isError ? "text-[var(--destructive)]" : "text-[var(--foreground)]", className)
          : "sr-only"
      }
      {...props}
    >
      {visible ? children : null}
    </div>
  );
}

export { StatusMessage };
