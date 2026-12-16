"use client";

/**
 * A disclosure menu: a trigger button with a small panel anchored under
 * it (Filters, table Columns, add-term menus). Panels use the Popover
 * API for top-layer promotion like the Hint component, positioned with
 * the same placeHint helper; they close on an outside press, Escape and
 * on selection.
 */
import * as React from "react";

import { placeHint } from "@/components/ui/hint";
import { cn } from "@/lib/utils";

// One menu open at a time, across every instance on the page.
let closeActiveMenu: (() => void) | null = null;

const PANEL_CLASS =
  "z-50 max-h-[60vh] w-64 overflow-y-auto rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-3 text-sm text-[var(--foreground)] shadow-md";

type MenuProps = {
  /** Trigger content; the caller styles the button through triggerClassName. */
  children: React.ReactNode;
  /** Panel content; receives close() so items can dismiss the menu. */
  panel: (close: () => void) => React.ReactNode;
  /** Accessible name for the trigger and the panel. */
  label: string;
  triggerClassName?: string;
  panelClassName?: string;
};

export function Menu({ children, panel, label, triggerClassName, panelClassName }: MenuProps) {
  const [open, setOpen] = React.useState(false);
  const panelId = React.useId();
  const triggerRef = React.useRef<HTMLButtonElement | null>(null);
  const panelRef = React.useRef<HTMLDivElement | null>(null);
  const openRef = React.useRef(false);

  React.useEffect(() => {
    openRef.current = open;
  }, [open]);

  const close = React.useCallback(() => setOpen(false), []);

  React.useEffect(() => {
    if (!open) return;
    const trigger = triggerRef.current;
    const panelEl = panelRef.current;
    if (!trigger || !panelEl) return;
    closeActiveMenu?.();
    closeActiveMenu = close;
    const reposition = () => {
      const a = trigger.getBoundingClientRect();
      const p = panelEl.getBoundingClientRect();
      const pos = placeHint(
        { top: a.top, left: a.left, width: a.width, height: a.height },
        { width: p.width, height: p.height },
        { width: window.innerWidth, height: window.innerHeight },
        "bottom",
      );
      panelEl.style.top = `${pos.top}px`;
      panelEl.style.left = `${pos.left}px`;
    };
    reposition();
    if (typeof panelEl.showPopover === "function") {
      try {
        panelEl.showPopover();
      } catch {
        // Ignore invalid state if unmounted concurrently.
      }
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        close();
        trigger.focus();
      }
    };
    const onOutside = (event: PointerEvent) => {
      const target = event.target;
      if (target instanceof Node && !panelEl.contains(target) && !trigger.contains(target)) close();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("scroll", reposition, true);
    window.addEventListener("resize", reposition);
    document.addEventListener("pointerdown", onOutside);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", reposition, true);
      window.removeEventListener("resize", reposition);
      document.removeEventListener("pointerdown", onOutside);
      if (typeof panelEl.hidePopover === "function") {
        try {
          panelEl.hidePopover();
        } catch {
          // Ignore invalid state if detached before cleanup.
        }
      }
      if (closeActiveMenu === close) closeActiveMenu = null;
    };
  }, [open, close]);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => setOpen(!open)}
        className={triggerClassName}
      >
        {children}
      </button>
      {open && (
        <div
          ref={panelRef}
          id={panelId}
          role="group"
          aria-label={label}
          popover="manual"
          className={cn(PANEL_CLASS, panelClassName)}
          style={{
            position: "fixed",
            // Reset the popover UA centering so top/left position the panel.
            right: "auto",
            bottom: "auto",
            margin: 0,
          }}
        >
          {panel(close)}
        </div>
      )}
    </>
  );
}

/** A labelled checkbox row inside a menu panel. */
export function MenuCheck({
  checked,
  onChange,
  children,
}: {
  checked: boolean;
  onChange: () => void;
  children: React.ReactNode;
}) {
  return (
    <label className="flex cursor-pointer items-center gap-2 py-1 text-sm font-normal">
      <input type="checkbox" checked={checked} onChange={onChange} className="size-4" />
      <span className="min-w-0 truncate">{children}</span>
    </label>
  );
}
