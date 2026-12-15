"use client";

import * as React from "react";

export type ShortcutHandlers = {
  /** j (1) and k (-1) move the selection. */
  onMove?: (delta: 1 | -1) => void;
  /** c marks the selected paper core. */
  onCore?: () => void;
  /** i includes the selected paper. */
  onInclude?: () => void;
  /** x excludes the selected paper. */
  onExclude?: () => void;
  /** u undoes the last action. */
  onUndo?: () => void;
};

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.tagName === "INPUT" ||
    target.tagName === "SELECT" ||
    target.tagName === "TEXTAREA" ||
    target.isContentEditable ||
    target.getAttribute("contenteditable") !== null
  );
}

/** Window-level j/k/c/i/x/u shortcuts (PUREsuggest and ASReview style):
 * move the selection, mark core, include, exclude, undo. Keys are
 * ignored while typing in inputs, selects, textareas or editable
 * regions, and with modifier keys held. The handlers are read at event
 * time, so callers can pass a fresh object each render. */
export function useShortcuts(handlers: ShortcutHandlers, enabled = true): void {
  const latest = React.useRef(handlers);
  React.useEffect(() => {
    latest.current = handlers;
  });
  React.useEffect(() => {
    if (!enabled) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (isTypingTarget(event.target)) return;
      const current = latest.current;
      switch (event.key) {
        case "j":
          current.onMove?.(1);
          break;
        case "k":
          current.onMove?.(-1);
          break;
        case "c":
          current.onCore?.();
          break;
        case "i":
          current.onInclude?.();
          break;
        case "x":
          current.onExclude?.();
          break;
        case "u":
          current.onUndo?.();
          break;
        default:
          return;
      }
      event.preventDefault();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [enabled]);
}
