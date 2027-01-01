"use client";

import * as React from "react";

import { cn } from "@/lib/utils";

export type ComboboxProps<T> = {
  /** Current text in the search input. */
  value: string;
  /** Called when the user edits the search input. */
  onValueChange: (value: string) => void;
  /** Whether the popup is logically open (e.g. focused/typing, not dismissed). */
  open: boolean;
  /** Called when the popup should open or close (focus, typing, Escape, outside click). */
  onOpenChange: (open: boolean) => void;
  /** Whether the popup should be displayed right now. Defaults to `open`. */
  showPopup?: boolean;
  /** Selectable options to render inside `role="listbox"`. */
  items: readonly T[];
  /** Stable unique key for each option. */
  getItemKey: (item: T) => string | number;
  /** Called when the user activates an option via Enter or pointer click. */
  onSelect: (item: T) => void;
  /** Renders the non-interactive visual contents of a single `role="option"` row. */
  renderOption: (item: T) => React.ReactNode;
  /** Whether results are currently loading. */
  loading?: boolean;
  /** Polite status announcement shown while `loading` is true. */
  loadingMessage?: string;
  /** Polite status announcement shown when `!loading` and `items` is empty. */
  emptyMessage?: string;
  /** Input `id` for associating an external `<label htmlFor={id}>`. */
  id?: string;
  /** Optional ref forwarded to the underlying `<input role="combobox">`. */
  inputRef?: React.Ref<HTMLInputElement>;
  /** Input placeholder text. */
  placeholder?: string;
  /** Accessible label for the combobox input when no external `<label>` is used. */
  ariaLabel?: string;
  /** Accessible label for the `role="listbox"` popup. */
  listboxLabel: string;
  /** Prevents activating options (e.g. while an async selection is in flight) without disabling the input. */
  selectDisabled?: boolean;
  /** Decorative leading icon rendered inside the input wrapper. */
  leadingIcon?: React.ReactNode;
  /** Decorative trailing icon (e.g. loading spinner) rendered inside the input wrapper. */
  trailingIcon?: React.ReactNode;
  /** Class applied to the root `relative` container. */
  className?: string;
  /** Class applied to the `<input role="combobox">`. */
  inputClassName?: string;
  /** Class applied to the positioned popup container when visible. */
  popupClassName?: string;
  /** Class applied to each `<li role="option">`. */
  optionClassName?: string;
  /** Class applied to the active `<li role="option">`. */
  activeOptionClassName?: string;
  /** Class applied to the visible `<div role="status">` message. */
  statusClassName?: string;
};

/**
 * Shared W3C ARIA 1.2 combobox with listbox popup primitive.
 *
 * Keeps DOM focus on the `<input role="combobox">` and tracks virtual focus
 * with `aria-activedescendant`, supports ArrowDown/ArrowUp/Home/End/Enter/Escape,
 * renders only direct `role="option"` children inside `role="listbox"`, and
 * announces loading/empty states from a persistent sibling `role="status"` node.
 */
export function Combobox<T>({
  value,
  onValueChange,
  open,
  onOpenChange,
  showPopup = open,
  items,
  getItemKey,
  onSelect,
  renderOption,
  loading = false,
  loadingMessage,
  emptyMessage,
  id,
  inputRef,
  placeholder,
  ariaLabel,
  listboxLabel,
  selectDisabled = false,
  leadingIcon,
  trailingIcon,
  className,
  inputClassName,
  popupClassName,
  optionClassName,
  activeOptionClassName = "bg-[var(--muted)] ring-2 ring-inset ring-[var(--ring)]",
  statusClassName = "px-2 py-1.5 text-sm text-[var(--muted-foreground)]",
}: ComboboxProps<T>) {
  const generatedId = React.useId();
  const listboxId = id ? `${id}-listbox` : `${generatedId}-listbox`;
  const rootRef = React.useRef<HTMLDivElement>(null);
  const [activeIndex, setActiveIndex] = React.useState(-1);

  const itemsSignature = items.map((item) => String(getItemKey(item))).join("\0");

  // Reset active option when the popup closes or the result list changes.
  React.useEffect(() => {
    if (!showPopup) setActiveIndex(-1);
  }, [showPopup]);

  React.useEffect(() => {
    setActiveIndex(-1);
  }, [itemsSignature]);

  // Close on outside click; blur alone would swallow option clicks.
  React.useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) {
        onOpenChange(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open, onOpenChange]);

  const showListbox = showPopup && items.length > 0;
  const resolvedActiveIndex =
    showListbox && activeIndex >= 0 && activeIndex < items.length ? activeIndex : -1;
  const activeOptionId =
    resolvedActiveIndex >= 0 ? `${listboxId}-option-${resolvedActiveIndex}` : undefined;

  const statusMessage = showPopup
    ? loading
      ? (loadingMessage ?? "")
      : items.length === 0
        ? (emptyMessage ?? "")
        : ""
    : "";

  const popupVisible = showListbox || Boolean(statusMessage);

  // Keep the active option scrolled into view during keyboard navigation.
  React.useEffect(() => {
    if (!activeOptionId) return;
    const activeEl = document.getElementById(activeOptionId);
    activeEl?.scrollIntoView?.({ block: "nearest" });
  }, [activeOptionId]);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;

    switch (event.key) {
      case "ArrowDown": {
        event.preventDefault();
        if (!open) {
          onOpenChange(true);
          if (items.length > 0) setActiveIndex(0);
          return;
        }
        if (items.length === 0) return;
        setActiveIndex((prev) => (prev < 0 ? 0 : (prev + 1) % items.length));
        break;
      }
      case "ArrowUp": {
        event.preventDefault();
        if (!open) {
          onOpenChange(true);
          if (items.length > 0) setActiveIndex(items.length - 1);
          return;
        }
        if (items.length === 0) return;
        setActiveIndex((prev) => (prev <= 0 ? items.length - 1 : prev - 1));
        break;
      }
      case "Home": {
        if (!showListbox) return;
        event.preventDefault();
        setActiveIndex(0);
        break;
      }
      case "End": {
        if (!showListbox) return;
        event.preventDefault();
        setActiveIndex(items.length - 1);
        break;
      }
      case "Enter": {
        if (!showListbox || resolvedActiveIndex < 0) return;
        event.preventDefault();
        if (!selectDisabled) {
          onSelect(items[resolvedActiveIndex]);
        }
        break;
      }
      case "Escape": {
        if (!popupVisible) return;
        // Also tells useSheetDialog that this Escape is used up.
        event.preventDefault();
        setActiveIndex(-1);
        onOpenChange(false);
        break;
      }
      default:
        break;
    }
  };

  return (
    <div
      ref={rootRef}
      className={cn("relative", className)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) onOpenChange(false);
      }}
    >
      <div className="relative">
        <input
          ref={inputRef}
          id={id}
          type="search"
          autoComplete="off"
          role="combobox"
          aria-expanded={showListbox}
          aria-controls={showListbox ? listboxId : undefined}
          aria-autocomplete="list"
          aria-activedescendant={activeOptionId}
          aria-label={ariaLabel}
          value={value}
          placeholder={placeholder}
          onChange={(event) => {
            onValueChange(event.target.value);
            onOpenChange(true);
          }}
          onFocus={() => onOpenChange(true)}
          onKeyDown={handleKeyDown}
          className={inputClassName}
        />
        {leadingIcon}
        {trailingIcon}
      </div>

      {/* Clicks on options, the scrollbar or a status line keep focus in the input. */}
      <div
        onMouseDown={(event) => event.preventDefault()}
        // Chrome puts scroll containers in the Tab order; Tab must leave the widget.
        tabIndex={-1}
        className={
          popupVisible
            ? cn(
                "absolute z-30 mt-1 max-h-72 overflow-y-auto rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] shadow-lg",
                popupClassName,
              )
            : "sr-only"
        }
      >
        <div
          role="status"
          aria-live="polite"
          aria-atomic="true"
          className={statusMessage ? statusClassName : "sr-only"}
        >
          {statusMessage}
        </div>
        {showListbox && (
          <ul id={listboxId} role="listbox" aria-label={listboxLabel}>
            {items.map((item, index) => {
              const active = index === resolvedActiveIndex;
              return (
                <li
                  key={getItemKey(item)}
                  id={`${listboxId}-option-${index}`}
                  role="option"
                  aria-selected={active}
                  aria-disabled={selectDisabled || undefined}
                  onMouseEnter={() => setActiveIndex(index)}
                  onClick={() => {
                    if (!selectDisabled) {
                      onSelect(item);
                    }
                  }}
                  className={cn(
                    "cursor-pointer select-none",
                    selectDisabled && "pointer-events-none opacity-50",
                    optionClassName,
                    active && activeOptionClassName,
                  )}
                >
                  {renderOption(item)}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </div>
  );
}
