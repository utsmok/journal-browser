"use client";

import * as React from "react";

import { focusElement } from "@/lib/focus";

/**
 * Move focus to a target element after React commits when `trigger` changes,
 * skipping the initial mount so page load never steals keyboard focus.
 */
export function useFocusTransition(
  trigger: unknown,
  getTarget: () => HTMLElement | null | undefined,
  options?: FocusOptions & { enabled?: boolean },
) {
  const mountedRef = React.useRef(false);
  const getTargetRef = React.useRef(getTarget);
  const preventScroll = options?.preventScroll;
  const enabled = options?.enabled ?? true;

  React.useEffect(() => {
    getTargetRef.current = getTarget;
  });

  React.useEffect(() => {
    if (!mountedRef.current) {
      mountedRef.current = true;
      return;
    }
    if (!enabled) return;
    focusElement(
      getTargetRef.current(),
      preventScroll === undefined ? undefined : { preventScroll },
    );
  }, [trigger, enabled, preventScroll]);
}
