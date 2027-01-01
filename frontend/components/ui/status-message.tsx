import * as React from "react";

import { cn } from "@/lib/utils";

interface StatusMessageProps {
  variant?: "status" | "error";
  inline?: boolean;
  className?: string;
  children: React.ReactNode;
}

/**
 * Live region for status and error text. It stays mounted while empty
 * (sr-only, so it takes no space) because screen readers only reliably
 * announce text inserted into a region that already exists.
 */
function StatusMessage({
  variant = "status",
  inline = false,
  className,
  children,
}: StatusMessageProps) {
  const isError = variant === "error";
  const Tag = inline ? "span" : "div";

  return (
    <Tag
      role={isError ? "alert" : "status"}
      aria-live={isError ? undefined : "polite"}
      aria-atomic="true"
      className={
        children
          ? cn(isError ? "text-[var(--destructive)]" : "text-[var(--foreground)]", className)
          : "sr-only"
      }
    >
      {children}
    </Tag>
  );
}

export { StatusMessage };
