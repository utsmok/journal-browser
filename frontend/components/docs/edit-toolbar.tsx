"use client";

import { useTranslations } from "next-intl";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { AdminError, adminLogin } from "@/lib/admin";

/** Minimum bottom clearance on desktop for the 48x48px FeedbackWidget at lg:bottom-6 + 16px. */
const DESKTOP_FEEDBACK_CLEARANCE_PX = 88;
/** Default lg:bottom-24 (6rem) offset when computed bottom is unavailable. */
const TOOLBAR_BOTTOM_FALLBACK_PX = 96;

/**
 * Docs toolbar (hidden in print): admin sign-in, the editing on/off
 * toggle, and "Save as PDF". Below lg it sits in the page flow so it never
 * covers the text; from lg up it floats above the feedback button. Shares
 * its sessionStorage token with /admin.
 */
export function EditToolbar({
  token,
  onToken,
  editing,
  setEditing,
  authError,
}: {
  token: string | null;
  onToken: (token: string | null) => void;
  editing: boolean;
  setEditing: (on: boolean) => void;
  authError: string | null;
}) {
  const t = useTranslations("docs");
  const toolbarRef = useRef<HTMLDivElement>(null);
  const syncRef = useRef<() => void>(() => {});
  const [loginOpen, setLoginOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const el = toolbarRef.current;
    if (!el || typeof window.matchMedia !== "function") return;

    const mql = window.matchMedia("(min-width: 1024px)");

    const update = (entries?: ResizeObserverEntry[]) => {
      if (!mql.matches) {
        document.documentElement.style.removeProperty("--scroll-pad-bottom");
        return;
      }
      const entry = entries?.[0];
      const boxHeight = entry?.borderBoxSize?.[0]?.blockSize ?? entry?.contentRect?.height;
      const rectHeight = el.getBoundingClientRect().height;
      const height = Math.ceil(rectHeight > 0 ? rectHeight : (boxHeight ?? 0));
      if (height > 0) {
        const computedBottom = Number.parseFloat(window.getComputedStyle(el).bottom);
        const bottomOffset =
          Number.isFinite(computedBottom) && computedBottom > 0
            ? computedBottom
            : TOOLBAR_BOTTOM_FALLBACK_PX;
        const clearance = Math.max(
          DESKTOP_FEEDBACK_CLEARANCE_PX,
          Math.ceil(bottomOffset + height + 16),
        );
        document.documentElement.style.setProperty("--scroll-pad-bottom", `${clearance}px`);
      }
    };

    syncRef.current = () => update();
    update();

    let ro: ResizeObserver | undefined;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(update);
      ro.observe(el);
    }

    const onMediaChange = () => update();
    mql.addEventListener("change", onMediaChange);

    return () => {
      syncRef.current = () => {};
      ro?.disconnect();
      mql.removeEventListener("change", onMediaChange);
      document.documentElement.style.removeProperty("--scroll-pad-bottom");
    };
  }, []);

  useEffect(() => {
    syncRef.current();
  }, [loginOpen, token, editing, authError, error]);

  async function signIn(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      onToken(await adminLogin(password));
      setLoginOpen(false);
      setPassword("");
      setEditing(true);
    } catch (err) {
      setError(
        err instanceof AdminError && err.status === 403
          ? t("toolbar.wrongPassword")
          : t("toolbar.signInFailed"),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      ref={toolbarRef}
      className="flex flex-col items-end gap-2 print:hidden lg:fixed lg:bottom-24 lg:right-6 lg:z-50"
    >
      {authError && (
        <p className="max-w-64 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-3 py-1.5 text-xs text-destructive shadow">
          {authError}
        </p>
      )}
      {token && (
        <Button
          size="sm"
          variant={editing ? "default" : "outline"}
          onClick={() => setEditing(!editing)}
        >
          {editing ? t("toolbar.editingOn") : t("toolbar.editingOff")}
        </Button>
      )}
      {loginOpen ? (
        <form
          onSubmit={signIn}
          className="flex w-56 flex-col gap-2 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] p-3 shadow-lg"
        >
          <Input
            type="password"
            autoFocus
            aria-label={t("toolbar.adminPassword")}
            placeholder={t("toolbar.adminPassword")}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="h-8 text-sm"
          />
          <div className="flex gap-2">
            <Button type="submit" size="sm" className="flex-1" disabled={busy}>
              {t("toolbar.signIn")}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => {
                setLoginOpen(false);
                setError(null);
              }}
            >
              {t("doc.cancel")}
            </Button>
          </div>
          {error && <p className="text-xs text-destructive">{error}</p>}
        </form>
      ) : (
        <div className="flex gap-2">
          {!token && (
            <Button
              size="sm"
              variant="outline"
              className="shadow"
              onClick={() => setLoginOpen(true)}
            >
              {t("toolbar.edit")}
            </Button>
          )}
          <Button size="sm" variant="outline" className="shadow" onClick={() => window.print()}>
            {t("toolbar.saveAsPdf")}
          </Button>
        </div>
      )}
    </div>
  );
}
