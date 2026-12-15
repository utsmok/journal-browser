"use client";

import { X } from "lucide-react";
import * as React from "react";

import { cn } from "@/lib/utils";

/**
 * Small modal dialog on the native <dialog> element: showModal() gives the
 * top layer, the focus trap and Esc; a click on the backdrop closes it (the
 * same light dismiss everywhere, without depending on `closedby`, which
 * Safari lacks). The parent owns the open state and gets onClose from the
 * Esc path, the close button, and the backdrop alike.
 */
export function Dialog({
  open,
  onClose,
  title,
  closeLabel,
  children,
  className,
}: {
  open: boolean;
  onClose: () => void;
  /** Heading inside the dialog; the dialog is labelled with it. */
  title: string;
  /** Accessible name for the icon-only close button. */
  closeLabel: string;
  children: React.ReactNode;
  className?: string;
}) {
  const ref = React.useRef<HTMLDialogElement>(null);
  const titleId = React.useId();

  // showModal()/close() stay with the DOM node; React only mirrors the prop.
  React.useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);

  // Clicks land on the <dialog> itself only when they hit the backdrop; the
  // bounding-rect check keeps clicks in the dialog's padding from closing it.
  const onClick = (event: React.MouseEvent<HTMLDialogElement>) => {
    const dialog = ref.current;
    if (!dialog || event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    const inside =
      event.clientX >= rect.left &&
      event.clientX <= rect.right &&
      event.clientY >= rect.top &&
      event.clientY <= rect.bottom;
    if (!inside) onClose();
  };

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      onClick={onClick}
      aria-labelledby={titleId}
      className={cn(
        "m-auto w-[min(36rem,calc(100vw-2rem))] rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-0 text-[var(--foreground)] shadow-lg backdrop:bg-black/50",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-3 border-b border-[var(--border)] px-4 py-3">
        <h2 id={titleId} className="text-base font-semibold">
          {title}
        </h2>
        <button
          type="button"
          className="rounded-[var(--radius)] p-1.5 text-[var(--muted-foreground)] hover:bg-[var(--muted)] hover:text-[var(--foreground)]"
          onClick={onClose}
        >
          <X className="size-4" aria-hidden />
          <span className="sr-only">{closeLabel}</span>
        </button>
      </div>
      <div className="max-h-[min(70vh,40rem)] overflow-y-auto px-4 py-4">{children}</div>
    </dialog>
  );
}
