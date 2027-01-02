/**
 * Shared programmatic focus utilities for WCAG 2.2 SC 2.4.3 (Focus Order).
 *
 * Moves focus to valid interactive controls or non-interactive headings/containers
 * without ever setting a positive `tabIndex` (avoiding WCAG failure F44).
 */

const NATIVELY_FOCUSABLE_SELECTOR = [
  "a[href]",
  "area[href]",
  "button:not(:disabled)",
  "input:not(:disabled):not([type='hidden'])",
  "select:not(:disabled)",
  "textarea:not(:disabled)",
  "iframe",
  "summary",
  "[contenteditable='']",
  "[contenteditable='true']",
].join(", ");

/** True when the element can receive programmatic focus without adding tabindex="-1". */
export function isNativelyFocusable(el: HTMLElement): boolean {
  if (el.hasAttribute("tabindex")) return true;
  return el.matches(NATIVELY_FOCUSABLE_SELECTOR);
}

/**
 * Move focus to `el`, adding `tabindex="-1"` when targeting a non-interactive
 * heading or container. Returns true when focus was attempted on a connected element.
 */
export function focusElement(el: HTMLElement | null | undefined, options?: FocusOptions): boolean {
  if (!el || !el.isConnected) return false;
  if (!isNativelyFocusable(el)) {
    el.setAttribute("tabindex", "-1");
  }
  el.focus(options);
  return true;
}

/**
 * Schedule a focus transition on the next animation frame so React commits and
 * layout updates (such as expanding a collapsed section) settle first.
 * Returns a cancel function.
 */
export function scheduleFocus(
  getTarget: () => HTMLElement | null | undefined,
  options?: FocusOptions,
): () => void {
  if (typeof window === "undefined" || typeof window.requestAnimationFrame !== "function") {
    focusElement(getTarget(), options);
    return () => {};
  }
  const frameId = window.requestAnimationFrame(() => {
    focusElement(getTarget(), options);
  });
  return () => {
    window.cancelAnimationFrame(frameId);
  };
}

/**
 * Resolve the preferred focus target within a section landmark or card:
 * 1. An interactive button inside the section's heading (e.g. CollapsibleCard toggle).
 * 2. The section's first heading (h1-h6).
 * 3. The section container itself.
 */
export function findSectionFocusTarget(section: HTMLElement): HTMLElement {
  const heading = section.querySelector<HTMLElement>("h1, h2, h3, h4, h5, h6");
  if (heading) {
    const toggle = heading.querySelector<HTMLButtonElement>("button:not(:disabled)");
    if (toggle) return toggle;
    return heading;
  }
  return section;
}
