"use client";

import { Info } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { cn } from "@/lib/utils";

const OPEN_DELAY_MS = 150;
const CLOSE_DELAY_MS = 150;
const LONG_PRESS_MS = 500;
const VIEWPORT_MARGIN = 8;
const ANCHOR_GAP = 6;

const PANEL_CLASS =
  "z-50 max-w-xs max-h-[60vh] overflow-y-auto rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-xs leading-relaxed text-[var(--foreground)] shadow-md";

const useIsomorphicLayoutEffect =
  typeof window === "undefined" ? React.useEffect : React.useLayoutEffect;

export type HintSide = "top" | "bottom";

export type Rect = { top: number; left: number; width: number; height: number };

type Size = { width: number; height: number };

/** Position for a hint panel: on the requested side of the anchor (below by
 * default), on the other side when that side has no room, and clamped into
 * the viewport with an 8 px margin. */
export function placeHint(
  anchor: Rect,
  hint: Size,
  viewport: Size,
  side: HintSide = "bottom",
): { top: number; left: number; side: HintSide } {
  const spaceAbove = anchor.top;
  const spaceBelow = viewport.height - (anchor.top + anchor.height);
  let placed = side;
  if (placed === "top" && spaceAbove < hint.height + ANCHOR_GAP) placed = "bottom";
  else if (placed === "bottom" && spaceBelow < hint.height + ANCHOR_GAP) placed = "top";
  let top =
    placed === "top"
      ? anchor.top - ANCHOR_GAP - hint.height
      : anchor.top + anchor.height + ANCHOR_GAP;
  const center = anchor.left + anchor.width / 2 - hint.width / 2;
  const left = Math.max(
    VIEWPORT_MARGIN,
    Math.min(center, viewport.width - hint.width - VIEWPORT_MARGIN),
  );
  top = Math.max(VIEWPORT_MARGIN, Math.min(top, viewport.height - hint.height - VIEWPORT_MARGIN));
  return { top, left, side: placed };
}

// One hint open at a time, across every instance on the page.
let closeActiveHint: (() => void) | null = null;

type HintBaseProps = {
  content: React.ReactNode;
  side?: HintSide;
  className?: string;
  children: React.ReactNode;
  /** Toggletip behaviour: a click pins open, a pointer press outside closes. */
  tip?: boolean;
  /** Accessible name for the disclosure region when `tip` is true. */
  tipLabel?: string;
};

function isFocusableElement(node: React.ReactNode): node is React.ReactElement {
  if (!React.isValidElement(node)) return false;
  if (
    typeof node.type === "string" &&
    ["button", "a", "input", "select", "textarea"].includes(node.type)
  )
    return true;
  return (node.props as Record<string, unknown>).tabIndex !== undefined;
}

function HintImpl({
  content,
  side = "top",
  className,
  children,
  tip = false,
  tipLabel,
}: HintBaseProps) {
  const hintId = React.useId();
  const [open, setOpen] = React.useState(false);
  const [pinned, setPinned] = React.useState(false);
  const [pos, setPos] = React.useState({ top: 0, left: 0, side });
  const triggerRef = React.useRef<HTMLSpanElement | null>(null);
  const panelRef = React.useRef<HTMLDivElement | null>(null);
  const openRef = React.useRef(false);
  const pinnedRef = React.useRef(false);
  const openTimer = React.useRef(0);
  const closeTimer = React.useRef(0);
  const pressTimer = React.useRef(0);
  const pointerDownRef = React.useRef(false);

  React.useEffect(() => {
    openRef.current = open;
  }, [open]);

  React.useEffect(() => {
    pinnedRef.current = pinned;
  }, [pinned]);

  React.useEffect(
    () => () => {
      window.clearTimeout(openTimer.current);
      window.clearTimeout(closeTimer.current);
      window.clearTimeout(pressTimer.current);
    },
    [],
  );

  const close = React.useCallback(() => {
    window.clearTimeout(openTimer.current);
    window.clearTimeout(closeTimer.current);
    window.clearTimeout(pressTimer.current);
    setPinned(false);
    setOpen(false);
  }, []);

  const updatePosition = React.useCallback(() => {
    const trigger = triggerRef.current;
    const panel = panelRef.current;
    if (!trigger || !panel) return;
    const a = trigger.getBoundingClientRect();
    const p = panel.getBoundingClientRect();
    setPos(
      placeHint(
        { top: a.top, left: a.left, width: a.width, height: a.height },
        { width: p.width, height: p.height },
        { width: window.innerWidth, height: window.innerHeight },
        side,
      ),
    );
  }, [side]);

  // Measure and show before the first paint, so the panel never flashes at
  // a stale position.
  useIsomorphicLayoutEffect(() => {
    if (!open) return;
    updatePosition();
    const panel = panelRef.current;
    if (panel && typeof panel.showPopover === "function") {
      try {
        panel.showPopover();
      } catch {
        // Ignore invalid state if unmounted concurrently.
      }
    }
    return () => {
      if (panel && typeof panel.hidePopover === "function") {
        try {
          panel.hidePopover();
        } catch {
          // Ignore invalid state if detached before cleanup.
        }
      }
    };
  }, [open, updatePosition]);

  React.useEffect(() => {
    if (!open) return;
    closeActiveHint?.();
    closeActiveHint = close;
    return () => {
      if (closeActiveHint === close) closeActiveHint = null;
    };
  }, [open, close]);

  React.useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        const active = document.activeElement;
        const focusInsidePanel = active instanceof Node && panelRef.current?.contains(active);
        close();
        if (focusInsidePanel) {
          const target = triggerRef.current?.querySelector<HTMLElement>(
            "button, a, input, select, textarea, [tabindex]",
          );
          (target ?? triggerRef.current)?.focus();
        }
      }
    };
    const onReposition = () => updatePosition();
    const onOutsidePress = (event: PointerEvent) => {
      const target = event.target;
      if (
        target instanceof Node &&
        !panelRef.current?.contains(target) &&
        !triggerRef.current?.contains(target)
      )
        close();
    };
    document.addEventListener("keydown", onKey);
    window.addEventListener("scroll", onReposition, true);
    window.addEventListener("resize", onReposition);
    if (tip) document.addEventListener("pointerdown", onOutsidePress);
    return () => {
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("scroll", onReposition, true);
      window.removeEventListener("resize", onReposition);
      if (tip) document.removeEventListener("pointerdown", onOutsidePress);
    };
  }, [open, close, updatePosition, tip]);

  const stopPress = () => window.clearTimeout(pressTimer.current);

  // The delay lets the pointer travel from the trigger onto the hint.
  const startCloseTimer = () => {
    if (pinnedRef.current) return;
    window.clearTimeout(openTimer.current);
    stopPress();
    window.clearTimeout(closeTimer.current);
    closeTimer.current = window.setTimeout(close, CLOSE_DELAY_MS);
  };

  // Enter and leave are derived from over and out with containment checks,
  // so the handlers can sit on the wrapper and reach the trigger element.
  const onWrapperPointerOver = (event: React.PointerEvent) => {
    const from = event.relatedTarget;
    if (from instanceof Node && triggerRef.current?.contains(from)) return;
    window.clearTimeout(closeTimer.current);
    if (!openRef.current) {
      window.clearTimeout(openTimer.current);
      openTimer.current = window.setTimeout(() => setOpen(true), OPEN_DELAY_MS);
    }
  };

  const onWrapperPointerOut = (event: React.PointerEvent) => {
    const to = event.relatedTarget;
    if (to instanceof Node && triggerRef.current?.contains(to)) return;
    startCloseTimer();
  };

  const onTriggerPointerDown = (event: React.PointerEvent) => {
    if (event.pointerType === "touch") {
      window.clearTimeout(pressTimer.current);
      pressTimer.current = window.setTimeout(() => setOpen(true), LONG_PRESS_MS);
    } else {
      pointerDownRef.current = true;
    }
  };

  const onTriggerPointerUp = () => {
    stopPress();
    pointerDownRef.current = false;
  };

  const onTriggerFocus = () => {
    if (pointerDownRef.current) {
      pointerDownRef.current = false;
      return;
    }
    window.clearTimeout(openTimer.current);
    window.clearTimeout(closeTimer.current);
    setOpen(true);
  };

  const onTriggerBlur = (event: React.FocusEvent) => {
    const next = event.relatedTarget;
    if (
      next instanceof Node &&
      (panelRef.current?.contains(next) || triggerRef.current?.contains(next))
    )
      return;
    close();
  };

  const onPanelBlur = (event: React.FocusEvent) => {
    const next = event.relatedTarget;
    if (
      next instanceof Node &&
      (panelRef.current?.contains(next) || triggerRef.current?.contains(next))
    )
      return;
    close();
  };

  const onTriggerClick = () => {
    if (!tip) return;
    window.clearTimeout(openTimer.current);
    window.clearTimeout(closeTimer.current);
    if (pinnedRef.current) {
      close();
    } else {
      setPinned(true);
      setOpen(true);
    }
  };

  const child = React.Children.count(children) === 1 ? React.Children.toArray(children)[0] : null;
  const triggerProps = {
    onPointerOver: onWrapperPointerOver,
    onPointerOut: onWrapperPointerOut,
    onPointerDown: onTriggerPointerDown,
    onPointerUp: onTriggerPointerUp,
    onPointerCancel: stopPress,
    onFocus: onTriggerFocus,
    onBlur: onTriggerBlur,
    onClick: onTriggerClick,
  };
  let trigger: React.ReactNode;
  if (isFocusableElement(child)) {
    const prevDescribedBy = (child.props as Record<string, unknown>)["aria-describedby"] as
      | string
      | undefined;
    const aria: Record<string, unknown> = {};
    if (!tip && (prevDescribedBy || open)) {
      aria["aria-describedby"] = [prevDescribedBy, open ? hintId : undefined]
        .filter(Boolean)
        .join(" ");
    } else if (prevDescribedBy) {
      aria["aria-describedby"] = prevDescribedBy;
    }
    if (tip) {
      aria["aria-expanded"] = open;
      aria["aria-controls"] = hintId;
    }
    trigger = (
      <span ref={triggerRef} className="inline-flex" {...triggerProps}>
        {React.cloneElement(child as React.ReactElement<Record<string, unknown>>, aria)}
      </span>
    );
  } else {
    trigger = (
      <span
        ref={triggerRef}
        tabIndex={0}
        className="cursor-help underline decoration-dotted underline-offset-2 focus-visible:rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
        {...triggerProps}
        aria-describedby={!tip && open ? hintId : undefined}
        aria-expanded={tip ? open : undefined}
        aria-controls={tip ? hintId : undefined}
      >
        {child ?? children}
      </span>
    );
  }

  return (
    <>
      {trigger}
      {open && (
        <div
          ref={panelRef}
          id={hintId}
          role={tip ? "region" : "tooltip"}
          aria-label={tip ? tipLabel : undefined}
          popover="manual"
          className={cn(PANEL_CLASS, className)}
          style={{
            position: "fixed",
            top: pos.top,
            left: pos.left,
            // The popover UA style centres with inset: 0 and margin: auto;
            // reset the other edges so top and left position the panel.
            right: "auto",
            bottom: "auto",
            margin: 0,
            display: "block",
          }}
          onPointerEnter={() => window.clearTimeout(closeTimer.current)}
          onPointerLeave={startCloseTimer}
          onBlur={onPanelBlur}
        >
          {content}
        </div>
      )}
    </>
  );
}

/** Shows `content` on hover, keyboard focus and long-press. When `children`
 * is a focusable element it gets `aria-describedby` while open; any other
 * content is wrapped in a focusable trigger with a dotted underline. */
export function Hint(props: Omit<HintBaseProps, "tip" | "tipLabel">) {
  return <HintImpl {...props} />;
}

/** A toggletip: a small info-icon button with `aria-label="More about
 * {label}"` that toggles open on click, Enter, hover and focus, stays open
 * while pinned or hovered/focused, and closes on re-click, Escape, an outside
 * press, blur or when the pointer leaves. */
export function InfoTip({
  label,
  content,
  side,
  className,
  triggerClassName,
}: {
  label: string;
  content: React.ReactNode;
  side?: HintSide;
  className?: string;
  triggerClassName?: string;
}) {
  const t = useTranslations("common");
  return (
    <HintImpl tip tipLabel={label} content={content} side={side} className={className}>
      <button
        type="button"
        aria-label={t("moreAbout", { label })}
        className={cn(
          "relative inline-flex size-4 items-center justify-center rounded-[var(--radius)] text-[var(--muted-foreground)] before:absolute before:-inset-3.5 before:content-[''] hover:text-[var(--foreground)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] min-[1024px]:before:-inset-1",
          triggerClassName,
        )}
      >
        <Info aria-hidden className="size-3.5" />
      </button>
    </HintImpl>
  );
}
