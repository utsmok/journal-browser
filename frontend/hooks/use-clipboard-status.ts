"use client";

import * as React from "react";

/**
 * Clipboard write helper with transient copied state, automatic timer cleanup,
 * and a polite status string suitable for a persistent `role="status"` live region.
 * Errors from insecure contexts or denied permissions are caught silently without
 * announcing a false success.
 */
export function useClipboardStatus({
  announcement,
  timeoutMs = 1500,
}: {
  announcement: string;
  timeoutMs?: number;
}) {
  const [copied, setCopied] = React.useState(false);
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
    setStatusMessage("");
  }, [clearTimer]);

  React.useEffect(() => clearTimer, [clearTimer]);

  const copy = React.useCallback(
    async (text: string): Promise<boolean> => {
      if (typeof navigator === "undefined" || !navigator.clipboard?.writeText) {
        return false;
      }
      try {
        await navigator.clipboard.writeText(text);
        clearTimer();
        setCopied(true);
        setStatusMessage(announcement);
        timerRef.current = setTimeout(() => {
          timerRef.current = null;
          setCopied(false);
          setStatusMessage("");
        }, timeoutMs);
        return true;
      } catch {
        return false;
      }
    },
    [announcement, timeoutMs, clearTimer],
  );

  return { copied, statusMessage, copy, reset };
}
