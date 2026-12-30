"use client";

import * as React from "react";

/**
 * Non-modal `<dialog>` lifecycle hook aligned with `useSheetDialog`'s opener
 * capture and focus restoration pattern. Keeps the background page interactive
 * (no `inert`, no scroll lock): opens via `el.show()`, focuses `initialFocusRef`,
 * dismisses on Escape, and returns focus to the triggering element on close when
 * that element remains connected and visible.
 */
export function useNonModalDialog({
  open,
  onClose,
  initialFocusRef,
  returnFocusTo,
}: {
  open: boolean;
  onClose: () => void;
  initialFocusRef?: React.RefObject<HTMLElement | null>;
  returnFocusTo?: React.RefObject<HTMLElement | null>;
}) {
  const dialogRef = React.useRef<HTMLDialogElement>(null);
  const headingId = React.useId();
  const onCloseRef = React.useRef(onClose);
  React.useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  React.useEffect(() => {
    const el = dialogRef.current;
    if (!open || !el) return;

    const opener =
      returnFocusTo?.current ??
      (document.activeElement instanceof HTMLElement ? document.activeElement : null);

    if (!el.open) {
      el.show();
    }
    (initialFocusRef?.current ?? el).focus();

    // Non-modal dialogs get no Escape handling from the browser.
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onCloseRef.current();
      }
    };
    document.addEventListener("keydown", onKeyDown);

    return () => {
      document.removeEventListener("keydown", onKeyDown);
      if (el.open) {
        el.close();
      }
      if (opener?.isConnected && opener.getClientRects().length > 0) {
        opener.focus();
      }
    };
  }, [open, initialFocusRef, returnFocusTo]);

  return { dialogRef, headingId };
}
