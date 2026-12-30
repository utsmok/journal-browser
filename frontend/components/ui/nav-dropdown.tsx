"use client";

import { usePathname } from "next/navigation";
import * as React from "react";

import { cn } from "@/lib/utils";

export type NavDropdownProps = {
  /** Content rendered inside the trigger button; receives `open` when passed as a function. */
  trigger: React.ReactNode | ((open: boolean) => React.ReactNode);
  triggerClassName?: string;
  triggerAriaLabel?: string;
  /** Classes applied to the disclosure `<ul>` panel. */
  panelClassName?: string;
  /** Classes applied to the outer relative wrapper. */
  className?: string;
  /** List items (`<li>` elements containing native `<Link>`s). */
  children: React.ReactNode | ((api: { close: () => void }) => React.ReactNode);
};

/**
 * Disclosure navigation dropdown following WAI-ARIA APG disclosure pattern:
 * - Trigger button uses `aria-expanded` and `aria-controls` (no `aria-haspopup="menu"`).
 * - Panel renders a semantic `<ul>` directly after the trigger in DOM order (no `role="menu"`).
 * - Closes on Escape (restoring focus to trigger), outside pointer down, blur leaving the
 *   container, and route changes.
 */
export function NavDropdown({
  trigger,
  triggerClassName,
  triggerAriaLabel,
  panelClassName,
  className,
  children,
}: NavDropdownProps) {
  const pathname = usePathname();
  const panelId = React.useId();
  const [open, setOpen] = React.useState(false);
  const containerRef = React.useRef<HTMLDivElement>(null);
  const triggerRef = React.useRef<HTMLButtonElement>(null);

  const close = React.useCallback(() => {
    setOpen(false);
  }, []);

  // Close on route change.
  React.useEffect(() => {
    setOpen(false);
  }, [pathname]);

  // Close on outside pointer down or Escape (restoring focus to trigger).
  React.useEffect(() => {
    if (!open) return;

    const onOutsidePointer = (event: PointerEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) {
        setOpen(false);
      }
    };

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };

    document.addEventListener("pointerdown", onOutsidePointer);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onOutsidePointer);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  const handleBlur = (event: React.FocusEvent<HTMLDivElement>) => {
    if (!open) return;
    const nextFocused = event.relatedTarget as Node | null;
    // No related target means a click: Safari does not focus clicked links, so
    // closing here would remove the link before its click. Outside clicks are
    // handled by the pointerdown listener.
    if (!nextFocused || containerRef.current?.contains(nextFocused)) {
      return;
    }
    setOpen(false);
  };

  return (
    <div ref={containerRef} onBlur={handleBlur} className={cn("relative", className)}>
      <button
        ref={triggerRef}
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        aria-label={triggerAriaLabel}
        onClick={() => setOpen((v) => !v)}
        className={triggerClassName}
      >
        {typeof trigger === "function" ? trigger(open) : trigger}
      </button>
      {open && (
        <ul id={panelId} className={cn("list-none", panelClassName)}>
          {typeof children === "function" ? children({ close }) : children}
        </ul>
      )}
    </div>
  );
}
