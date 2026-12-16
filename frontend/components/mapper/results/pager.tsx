"use client";

/**
 * The shared 50-at-a-time pager under the list and table rows.
 */
import { useTranslations } from "next-intl";
import * as React from "react";

import { Button } from "@/components/ui/button";

export const PAGE = 50;

/** Rows-per-page state that resets when the filtered row count changes. */
export function usePageLimit(total: number) {
  const [limit, setLimit] = React.useState(PAGE);
  React.useEffect(() => setLimit(PAGE), [total]);
  return {
    limit,
    hasMore: total > limit,
    more: () => setLimit((prev) => prev + PAGE),
  };
}

export function ShowMoreButton({ onClick }: { onClick: () => void }) {
  const t = useTranslations("mapperResults");
  return (
    <Button variant="outline" onClick={onClick}>
      {t("list.showMore")}
    </Button>
  );
}
