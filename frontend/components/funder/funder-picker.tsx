"use client";

import { Loader2, Search, X } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import * as React from "react";

import { Combobox } from "@/components/ui/combobox";
import { Hint } from "@/components/ui/hint";
import { useFunders } from "@/hooks/use-api";
import { useDebounced } from "@/hooks/use-debounced";
import { useInstitution } from "@/hooks/use-institution";
import { focusElement } from "@/lib/focus";
import { countryName } from "@/lib/format";
import { useFunderPrefs } from "@/lib/funder-prefs";
import { cn } from "@/lib/utils";

/** Debounced funder picker: search the Jisc OPF canon, select a funder
 * (persisted in localStorage), and open its detail page from the selected chip. */
export function FunderPicker({ fullWidth = false }: { fullWidth?: boolean } = {}) {
  const inst = useInstitution();
  const t = useTranslations("common");
  const [funder, setFunder] = useFunderPrefs();
  const [input, setInput] = React.useState("");
  const [open, setOpen] = React.useState(false);
  const debounced = useDebounced(input, 150);
  const clearButtonRef = React.useRef<HTMLButtonElement>(null);
  const inputRef = React.useRef<HTMLInputElement>(null);
  const pendingFocusRef = React.useRef<"clear" | "input" | null>(null);

  const funders = useFunders(debounced, open);

  React.useEffect(() => {
    const intent = pendingFocusRef.current;
    if (!intent) return;
    if (intent === "clear" && funder) {
      pendingFocusRef.current = null;
      focusElement(clearButtonRef.current);
    } else if (intent === "input" && !funder) {
      pendingFocusRef.current = null;
      focusElement(inputRef.current);
    }
  }, [funder]);

  if (funder) {
    return (
      <div
        className={cn(
          "inline-flex h-9 items-center justify-between gap-1.5 rounded-[var(--radius)] border border-[var(--brand-tint-border)] bg-[var(--brand-tint-bg)] px-2.5 text-xs font-medium text-[var(--primary-text)]",
          fullWidth && "flex w-full",
        )}
      >
        <span className={cn("truncate", fullWidth ? "min-w-0 flex-1" : "max-w-[220px]")}>
          <Hint content={t("funder.selectedTitle", { name: funder.name })}>
            {t("funder.selectedLabel", { name: funder.name })}
          </Hint>
        </span>
        {inst && (
          <Link
            href={`/${inst}/funders/${funder.id}`}
            aria-label={t("funder.openPageTitle", { name: funder.name })}
            className="inline-flex min-h-11 shrink-0 items-center rounded px-1 py-0.5 text-xs min-[1024px]:min-h-0 font-medium text-[var(--primary-text)] underline-offset-2 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)]"
          >
            {t("funder.view")}
          </Link>
        )}
        <button
          ref={clearButtonRef}
          type="button"
          aria-label={t("funder.clearLabel", { name: funder.name })}
          className="shrink-0 rounded p-0.5 hover:bg-black/5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] dark:hover:bg-white/10"
          onClick={() => {
            pendingFocusRef.current = "input";
            setFunder(null);
          }}
        >
          <X aria-hidden className="size-3.5" />
        </button>
      </div>
    );
  }

  const showPopup = open && debounced.trim().length >= 2;

  return (
    <Combobox
      inputRef={inputRef}
      value={input}
      onValueChange={setInput}
      open={open}
      onOpenChange={setOpen}
      showPopup={showPopup}
      items={funders.data?.items ?? []}
      getItemKey={(f) => f.id}
      loading={funders.isPending}
      loadingMessage={t("funder.searching")}
      emptyMessage={funders.data && t("funder.noMatches", { query: debounced })}
      placeholder={t("funder.placeholder")}
      ariaLabel={t("funder.inputLabel")}
      listboxLabel={t("funder.resultsLabel")}
      className={cn(fullWidth && "w-full")}
      inputClassName={cn(
        "h-9 rounded-[var(--radius)] border border-[var(--input)] bg-[var(--background)] pl-7 pr-7 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2",
        fullWidth ? "w-full" : "w-40 min-[560px]:w-56",
      )}
      popupClassName={cn("p-1 text-sm", fullWidth ? "left-0 right-0 min-w-64" : "w-72")}
      optionClassName="flex items-center gap-2 rounded px-2 py-1.5 text-left"
      statusClassName="px-2 py-1.5 text-sm opacity-60"
      leadingIcon={
        <Search
          aria-hidden
          className="pointer-events-none absolute left-2 top-2.5 size-3.5 opacity-50"
        />
      }
      trailingIcon={
        open && funders.isFetching ? (
          <Loader2
            aria-hidden
            className="pointer-events-none absolute right-2 top-2.5 size-3.5 animate-spin text-[var(--muted-foreground)]"
          />
        ) : null
      }
      onSelect={(f) => {
        pendingFocusRef.current = "clear";
        setFunder({ id: f.id, name: f.name ?? t("funder.fallbackName", { id: f.id }) });
        setOpen(false);
        setInput("");
      }}
      renderOption={(f) => (
        <>
          <span className="min-w-0 flex-1">
            <span className="block truncate font-medium">{f.name}</span>
            <span className="block text-xs opacity-70">
              {countryName(f.country) || (f.country ?? "").toUpperCase()}
              {f.policy_structured ? "" : t("funder.textOnlyPolicy")}
            </span>
          </span>
          <span
            title={t("funder.worksTitle", { count: f.n_ut_works })}
            className="shrink-0 rounded-full bg-[var(--muted)] px-1.5 py-0.5 text-xs tabular-nums"
          >
            <span aria-hidden>{f.n_ut_works}</span>
            <span className="sr-only">{t("funder.worksTitle", { count: f.n_ut_works })}</span>
          </span>
        </>
      )}
    />
  );
}
