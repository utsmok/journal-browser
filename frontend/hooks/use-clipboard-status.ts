"use client";

import * as React from "react";

/**
 * Clipboard write helper with transient copied/failed state, automatic timer cleanup,
 * and a polite status string suitable for a persistent `role="status"` live region.
 * Errors from insecure contexts or denied permissions are caught without announcing
 * a false success, and announce `failureAnnouncement` when provided.
 */
export function useClipboardStatus({
  announcement,
  failureAnnouncement,
  timeoutMs = 1500,
}: {
  announcement: string;
  failureAnnouncement?: string;
  timeoutMs?: number;
}) {
  const [copied, setCopied] = React.useState(false);
  const [failed, setFailed] = React.useState(false);
  const [statusMessage, setStatusMessage] = React.useState("");
  const timerRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearTimer = React.useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const reset = React.useCallback(() => {
    clearTimer();
    setCopied(false);
    setFailed(false);
    setStatusMessage("");
  }, [clearTimer]);

  React.useEffect(() => clearTimer, [clearTimer]);

  const scheduleReset = React.useCallback(() => {
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      setCopied(false);
      setFailed(false);
      setStatusMessage("");
    }, timeoutMs);
  }, [timeoutMs]);

  const copy = React.useCallback(
    async (text: string): Promise<boolean> => {
      const announceFailure = () => {
        if (!failureAnnouncement) return;
        clearTimer();
        setCopied(false);
        setFailed(true);
        setStatusMessage(failureAnnouncement);
        scheduleReset();
      };
      if (typeof navigator === "undefined" || !navigator.clipboard?.writeText) {
        announceFailure();
        return false;
      }
      try {
        await navigator.clipboard.writeText(text);
        clearTimer();
        setCopied(true);
        setFailed(false);
        setStatusMessage(announcement);
        scheduleReset();
        return true;
      } catch {
        announceFailure();
        return false;
      }
    },
    [announcement, failureAnnouncement, clearTimer, scheduleReset],
  );

  return { copied, failed, statusMessage, copy, reset };
}
