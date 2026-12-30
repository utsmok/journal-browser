"use client";

import * as React from "react";

import { cn } from "@/lib/utils";

type TabsContextValue = {
  baseId: string;
  value: string;
  onValueChange: (value: string) => void;
};

const TabsContext = React.createContext<TabsContextValue | null>(null);

export function useOptionalTabsContext(): TabsContextValue | null {
  return React.useContext(TabsContext);
}

function useTabsContext(): TabsContextValue {
  const ctx = React.useContext(TabsContext);
  if (!ctx) {
    throw new Error("TabList, Tab, and TabPanel must be rendered inside <Tabs>.");
  }
  return ctx;
}

function isRtlElement(el: HTMLElement): boolean {
  const dirAncestor = el.closest<HTMLElement>("[dir]");
  if (dirAncestor) {
    const dir = dirAncestor.getAttribute("dir")?.toLowerCase();
    if (dir === "rtl") return true;
    if (dir === "ltr") return false;
  }
  if (typeof window !== "undefined") {
    return window.getComputedStyle(el).direction === "rtl";
  }
  return false;
}

function mergeRefs<T>(...refs: Array<React.Ref<T> | undefined>): React.RefCallback<T> {
  return (node) => {
    for (const ref of refs) {
      if (!ref) continue;
      if (typeof ref === "function") {
        ref(node);
      } else {
        (ref as React.MutableRefObject<T | null>).current = node;
      }
    }
  };
}

/**
 * Keyboard navigation for a horizontal `role="tablist"` container.
 * Handles ArrowLeft, ArrowRight (reversed in RTL), Home, and End with wrapping,
 * moving focus and activating the target tab.
 */
export function useRovingTablist<T extends HTMLElement = HTMLDivElement>(
  onSelect: (value: string) => void,
) {
  const tablistRef = React.useRef<T | null>(null);

  const onKeyDown = React.useCallback(
    (event: React.KeyboardEvent<T>) => {
      if (event.altKey || event.ctrlKey || event.metaKey) return;
      if (
        event.key !== "ArrowRight" &&
        event.key !== "ArrowLeft" &&
        event.key !== "Home" &&
        event.key !== "End"
      ) {
        return;
      }

      const container = tablistRef.current;
      if (!container) return;

      const tabs = Array.from(
        container.querySelectorAll<HTMLElement>(
          '[role="tab"]:not([disabled]):not([aria-disabled="true"])',
        ),
      );
      if (tabs.length === 0) return;

      const targetTab = (event.target as HTMLElement | null)?.closest<HTMLElement>('[role="tab"]');
      const currentIndex = targetTab ? tabs.indexOf(targetTab) : -1;
      if (currentIndex === -1) return;

      const rtl = isRtlElement(container);
      let nextIndex = currentIndex;

      if (event.key === "Home") {
        nextIndex = 0;
      } else if (event.key === "End") {
        nextIndex = tabs.length - 1;
      } else if (event.key === "ArrowRight") {
        nextIndex = (currentIndex + (rtl ? -1 : 1) + tabs.length) % tabs.length;
      } else if (event.key === "ArrowLeft") {
        nextIndex = (currentIndex + (rtl ? 1 : -1) + tabs.length) % tabs.length;
      }

      const nextTab = tabs[nextIndex];
      if (!nextTab) return;

      event.preventDefault();
      nextTab.focus();
      const nextValue = nextTab.dataset.tabValue;
      if (nextValue !== undefined) {
        onSelect(nextValue);
      }
    },
    [onSelect],
  );

  return { tablistRef, onKeyDown };
}

export function Tabs<T extends string>({
  value,
  onValueChange,
  children,
}: {
  value: T;
  onValueChange: (value: T) => void;
  children: React.ReactNode;
}) {
  const baseId = React.useId();
  const handleValueChange = React.useCallback(
    (next: string) => {
      onValueChange(next as T);
    },
    [onValueChange],
  );
  const ctx = React.useMemo(
    () => ({ baseId, value, onValueChange: handleValueChange }),
    [baseId, value, handleValueChange],
  );

  return <TabsContext.Provider value={ctx}>{children}</TabsContext.Provider>;
}

export function TabList({ className, onKeyDown, ref, ...props }: React.ComponentProps<"div">) {
  const { onValueChange } = useTabsContext();
  const { tablistRef, onKeyDown: handleRovingKeyDown } =
    useRovingTablist<HTMLDivElement>(onValueChange);

  return (
    <div
      ref={mergeRefs(tablistRef, ref)}
      role="tablist"
      onKeyDown={(event) => {
        onKeyDown?.(event);
        if (!event.defaultPrevented) {
          handleRovingKeyDown(event);
        }
      }}
      className={className}
      {...props}
    />
  );
}

export function Tab({
  value,
  className,
  onClick,
  ...props
}: Omit<React.ComponentProps<"button">, "value" | "role" | "type"> & {
  value: string;
}) {
  const { baseId, value: activeValue, onValueChange } = useTabsContext();
  const active = activeValue === value;

  return (
    <button
      type="button"
      role="tab"
      id={`${baseId}-tab-${value}`}
      aria-selected={active}
      aria-controls={`${baseId}-panel-${value}`}
      tabIndex={active ? 0 : -1}
      data-tab-value={value}
      onClick={(event) => {
        onValueChange(value);
        onClick?.(event);
      }}
      className={className}
      {...props}
    />
  );
}

export function TabPanel({
  value,
  forceMount = false,
  className,
  ...props
}: Omit<React.ComponentProps<"div">, "role"> & {
  value: string;
  forceMount?: boolean;
}) {
  const { baseId, value: activeValue } = useTabsContext();
  const active = activeValue === value;

  if (!active && !forceMount) {
    return null;
  }

  return (
    <div
      role="tabpanel"
      id={`${baseId}-panel-${value}`}
      aria-labelledby={`${baseId}-tab-${value}`}
      hidden={!active}
      className={cn(className)}
      {...props}
    />
  );
}
