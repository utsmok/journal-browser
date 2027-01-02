"use client";

import * as React from "react";

const APPLE_PLATFORM_RE = /Mac|iPhone|iPad|iPod/i;

const emptySubscribe = () => () => {};

function isApplePlatform(): boolean {
  if (typeof navigator === "undefined") return false;
  const nav = navigator as Navigator & { userAgentData?: { platform?: string } };
  const platform = nav.userAgentData?.platform || navigator.platform || navigator.userAgent;
  return APPLE_PLATFORM_RE.test(platform);
}

function getShortcutLabel(): string {
  return isApplePlatform() ? "⌘K" : "Ctrl+K";
}

function getServerShortcutLabel(): string {
  return "Ctrl+K";
}

/** Visual keyboard-shortcut hint rendered inside listing search inputs. */
export function SearchShortcutHint() {
  const label = React.useSyncExternalStore(
    emptySubscribe,
    getShortcutLabel,
    getServerShortcutLabel,
  );

  return (
    <kbd
      aria-hidden
      className="pointer-events-none absolute right-2.5 top-1/2 hidden -translate-y-1/2 rounded border border-[var(--border)] bg-[var(--muted)] px-1.5 py-0.5 text-[11px] text-[var(--muted-foreground)] [@media(hover:hover)_and_(pointer:fine)]:block"
    >
      {label}
    </kbd>
  );
}
