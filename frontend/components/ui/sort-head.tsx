"use client";

import { ArrowDown, ArrowUp, ChevronsUpDown } from "lucide-react";
import { useTranslations } from "next-intl";

import { Hint } from "@/components/ui/hint";
import { cn } from "@/lib/utils";

/** The shared table sort button: the label, a `size-3` direction icon, and
 * the caller's `hint` followed by the sort-state sentence inside a `Hint`.
 * `natural` picks the "reverse"/"reset" sentence for the sorted state. */
export function SortHead({
  label,
  hint,
  direction,
  natural = "asc",
  onClick,
  className,
}: {
  label: string;
  hint?: string;
  direction: "asc" | "desc" | null;
  natural?: "asc" | "desc";
  onClick: () => void;
  className?: string;
}) {
  const t = useTranslations("common");
  const Icon = !direction ? ChevronsUpDown : direction === "asc" ? ArrowUp : ArrowDown;
  const stateSentence = !direction
    ? t("sortHead.sortBy", { label })
    : direction === "asc"
      ? t(natural === "asc" ? "sortHead.sortedAscReverse" : "sortHead.sortedAscReset")
      : t(natural === "desc" ? "sortHead.sortedDescReverse" : "sortHead.sortedDescReset");
  const content = hint ? `${hint} ${stateSentence}` : stateSentence;
  return (
    <Hint content={content}>
      <button
        type="button"
        onClick={onClick}
        className={cn("inline-flex items-center gap-1 hover:text-[var(--foreground)]", className)}
      >
        {label}
        <Icon
          aria-hidden
          className={cn("size-3", direction ? "text-[var(--primary-text)]" : "opacity-50")}
        />
      </button>
    </Hint>
  );
}
