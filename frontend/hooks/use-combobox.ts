"use client";

import * as React from "react";

export interface UseComboboxOptions<T> {
  items: readonly T[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSelect: (item: T) => void;
  canOpen?: boolean;
  idPrefix?: string;
}

/**
 * ARIA combobox + listbox interaction hook with active-descendant tracking,
 * keyboard navigation (ArrowDown, ArrowUp, Home, End, Enter, Escape),
 * outside-click dismissal, and blur containment.
 */
export function useCombobox<T>({
  items,
  open,
  onOpenChange,
  onSelect,
  canOpen = true,
  idPrefix,
}: UseComboboxOptions<T>) {
  const generatedId = React.useId();
  const baseId = idPrefix ?? generatedId;
  const listboxId = `${baseId}-listbox`;
  const containerRef = React.useRef<HTMLDivElement>(null);
  const [rawActiveIndex, setActiveIndex] = React.useState(-1);

  const activeIndex =
    open && rawActiveIndex >= 0 && rawActiveIndex < items.length ? rawActiveIndex : -1;

  const getOptionId = React.useCallback((index: number) => `${baseId}-option-${index}`, [baseId]);

  React.useEffect(() => {
    if (!open) {
      setActiveIndex(-1);
      return;
    }
    const handlePointerDown = (event: MouseEvent) => {
      const container = containerRef.current;
      if (container && !container.contains(event.target as Node)) {
        onOpenChange(false);
      }
    };
    document.addEventListener("mousedown", handlePointerDown);
    return () => document.removeEventListener("mousedown", handlePointerDown);
  }, [open, onOpenChange]);

  const handleContainerBlur = React.useCallback(
    (event: React.FocusEvent<HTMLDivElement>) => {
      const next = event.relatedTarget as Node | null;
      if (!containerRef.current?.contains(next)) {
        onOpenChange(false);
      }
    },
    [onOpenChange],
  );

  const handleInputKeyDown = React.useCallback(
    (event: React.KeyboardEvent<HTMLInputElement>) => {
      const count = items.length;
      if (event.key === "ArrowDown") {
        if (!open) {
          if (canOpen) {
            event.preventDefault();
            onOpenChange(true);
            setActiveIndex(count > 0 ? 0 : -1);
          }
          return;
        }
        if (count > 0) {
          event.preventDefault();
          setActiveIndex((prev) => (prev < 0 || prev >= count - 1 ? 0 : prev + 1));
        }
      } else if (event.key === "ArrowUp") {
        if (!open) {
          if (canOpen) {
            event.preventDefault();
            onOpenChange(true);
            setActiveIndex(count > 0 ? count - 1 : -1);
          }
          return;
        }
        if (count > 0) {
          event.preventDefault();
          setActiveIndex((prev) => (prev <= 0 || prev >= count ? count - 1 : prev - 1));
        }
      } else if (event.key === "Home") {
        if (open && count > 0) {
          event.preventDefault();
          setActiveIndex(0);
        }
      } else if (event.key === "End") {
        if (open && count > 0) {
          event.preventDefault();
          setActiveIndex(count - 1);
        }
      } else if (event.key === "Enter") {
        if (open && activeIndex >= 0) {
          const item = items[activeIndex];
          if (item !== undefined) {
            event.preventDefault();
            onSelect(item);
            setActiveIndex(-1);
            onOpenChange(false);
          }
        }
      } else if (event.key === "Escape") {
        if (open) {
          event.preventDefault();
          event.stopPropagation();
          setActiveIndex(-1);
          onOpenChange(false);
        }
      }
    },
    [items, open, canOpen, activeIndex, onOpenChange, onSelect],
  );

  const getContainerProps = () => ({
    ref: containerRef,
    onBlur: handleContainerBlur,
  });

  const getInputProps = () => ({
    role: "combobox" as const,
    "aria-expanded": open,
    "aria-controls": listboxId,
    "aria-autocomplete": "list" as const,
    "aria-activedescendant": activeIndex >= 0 ? getOptionId(activeIndex) : undefined,
    onKeyDown: handleInputKeyDown,
  });

  const getListboxProps = () => ({
    id: listboxId,
    role: "listbox" as const,
  });

  const getOptionProps = (index: number) => ({
    id: getOptionId(index),
    role: "option" as const,
    "aria-selected": activeIndex === index,
    tabIndex: -1,
    onMouseEnter: () => setActiveIndex(index),
    onMouseDown: (event: React.MouseEvent) => {
      event.preventDefault();
    },
    onClick: () => {
      const item = items[index];
      if (item !== undefined) {
        onSelect(item);
        setActiveIndex(-1);
        onOpenChange(false);
      }
    },
  });

  return {
    containerRef,
    activeIndex,
    setActiveIndex,
    listboxId,
    getContainerProps,
    getInputProps,
    getListboxProps,
    getOptionProps,
  };
}
