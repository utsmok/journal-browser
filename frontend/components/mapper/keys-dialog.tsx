"use client";

import { ExternalLink } from "lucide-react";
import { useTranslations } from "next-intl";
import * as React from "react";

import { KEYS_REQUIRED_EVENT, mapperPost, type MapperKeysCheck } from "@/lib/mapper/api";
import {
  clearMapperKeys,
  KEYS_CHANGED_EVENT,
  keysRemembered,
  loadMapperKeys,
  MAPPER_SOURCES,
  saveMapperKeys,
  type MapperKeys,
  type MapperSource,
} from "@/lib/mapper/keys";

import { Dialog } from "@/components/mapper/workspace/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

/** Where each key comes from; shown next to the field. */
const SIGNUP_LINKS: Record<MapperSource, string> = {
  openalex: "https://openalex.org/settings/api",
  semanticscholar: "https://www.semanticscholar.org/product/api#api-key-form",
  pubmed: "https://account.ncbi.nlm.nih.gov/settings/",
  opencitations: "https://opencitations.net/accesstoken",
  core: "https://core.ac.uk/services/api#form",
};

/** Listens for the 402 "budget spent" signal and renders the dialog. Mount
 * one host in the mapper layout so every mapper page can open it. */
export function KeysDialogHost() {
  const [open, setOpen] = React.useState(false);
  const [fromBudget, setFromBudget] = React.useState(false);
  React.useEffect(() => {
    const openIt = (event: Event) => {
      const reason =
        event instanceof CustomEvent ? (event.detail as { reason?: string } | null) : null;
      setFromBudget(reason?.reason === "budget");
      setOpen(true);
    };
    window.addEventListener(KEYS_REQUIRED_EVENT, openIt);
    return () => window.removeEventListener(KEYS_REQUIRED_EVENT, openIt);
  }, []);
  return (
    <KeysDialog
      open={open}
      fromBudget={fromBudget}
      onClose={() => {
        setOpen(false);
        setFromBudget(false);
      }}
    />
  );
}

export function KeysDialog({
  open,
  onClose,
  fromBudget = false,
}: {
  open: boolean;
  onClose: () => void;
  /** True when the dialog opened because the server OpenAlex budget ran out. */
  fromBudget?: boolean;
}) {
  const t = useTranslations("mapper");
  const [keys, setKeys] = React.useState<MapperKeys>({});
  const [remember, setRemember] = React.useState(false);
  const [result, setResult] = React.useState<MapperKeysCheck | null>(null);
  const [checking, setChecking] = React.useState(false);
  const [checkError, setCheckError] = React.useState(false);

  // Mirror the stored keys whenever the dialog shows.
  React.useEffect(() => {
    if (!open) return;
    setKeys(loadMapperKeys());
    setRemember(keysRemembered());
    setResult(null);
    setCheckError(false);
  }, [open]);

  React.useEffect(() => {
    const onChange = () => {
      setKeys(loadMapperKeys());
      setRemember(keysRemembered());
    };
    window.addEventListener(KEYS_CHANGED_EVENT, onChange);
    return () => window.removeEventListener(KEYS_CHANGED_EVENT, onChange);
  }, []);

  const save = (next: MapperKeys, nextRemember: boolean) => {
    setKeys(next);
    saveMapperKeys(next, nextRemember);
  };

  const check = async () => {
    setChecking(true);
    setCheckError(false);
    try {
      // The check validates what is stored right now.
      setResult(await mapperPost<MapperKeysCheck>("/keys/check"));
    } catch {
      setCheckError(true);
    } finally {
      setChecking(false);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t("keys.title")}
      closeLabel={t("close")}
      className="w-[min(40rem,calc(100vw-2rem))]"
    >
      <p className="max-w-prose text-sm text-[var(--muted-foreground)]">{t("keys.intro")}</p>
      {fromBudget && (
        <p className="mt-3 rounded-[var(--radius)] border border-[var(--border)] bg-[var(--brand-tint-bg)] px-3 py-2 text-sm">
          {t("keys.budgetRequested")}
        </p>
      )}
      <ul className="mt-4 space-y-4">
        {MAPPER_SOURCES.map((source) => (
          <li key={source} className="grid gap-1">
            <label className="text-sm font-medium" htmlFor={`mapper-key-${source}`}>
              {t("keys.key", { source: t(`keys.source.${source}`) })}
            </label>
            <div className="flex gap-2">
              <Input
                id={`mapper-key-${source}`}
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={keys[source] ?? ""}
                onChange={(event) => save({ ...keys, [source]: event.target.value }, remember)}
                className="flex-1"
              />
              <a
                href={SIGNUP_LINKS[source]}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 whitespace-nowrap px-2 text-sm text-[var(--primary-text)] underline-offset-4 hover:underline"
              >
                {t("keys.getKey")}
                <ExternalLink className="size-3.5" aria-hidden />
              </a>
            </div>
            {result && (
              <p className="text-xs text-[var(--muted-foreground)]">
                {result.sources[source]
                  ? t("keys.checkOk")
                  : source in result.sources
                    ? t("keys.checkFailed")
                    : ""}
              </p>
            )}
          </li>
        ))}
      </ul>
      <div className="mt-4 flex items-center gap-2">
        <input
          id="mapper-keys-remember"
          type="checkbox"
          checked={remember}
          onChange={(event) => save(keys, event.target.checked)}
          className="size-4"
        />
        <label htmlFor="mapper-keys-remember" className="text-sm">
          {t("keys.remember")}
        </label>
      </div>
      <p className="mt-1 text-xs text-[var(--muted-foreground)]">{t("keys.rememberHint")}</p>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Button size="sm" onClick={check} disabled={checking}>
          {checking ? t("keys.checking") : t("keys.check")}
        </Button>
        <Button
          size="sm"
          variant="outline"
          onClick={() => {
            clearMapperKeys();
            setResult(null);
          }}
        >
          {t("keys.clear")}
        </Button>
        {checkError && (
          <span className="text-sm text-[var(--destructive)]">{t("keys.checkError")}</span>
        )}
      </div>
    </Dialog>
  );
}
