"use client";

import { usePathname, useSearchParams } from "next/navigation";
import * as React from "react";

import {
  readCitedParams,
  writeCitedParams,
  type CitedParams,
  type UpdateCitedParams,
} from "@/components/cited/cited-params";
import { replaceSearchParams } from "@/lib/url-params";

/** `[params, update]`: the cited page state in the URL and its updater. */
export function useCitedParams(): readonly [CitedParams, UpdateCitedParams] {
  const sp = useSearchParams();
  const pathname = usePathname();
  const params = React.useMemo(() => readCitedParams(sp), [sp]);
  const update: UpdateCitedParams = React.useCallback(
    (patch) => {
      const current = readCitedParams(
        new URLSearchParams(typeof window !== "undefined" ? window.location.search : sp.toString()),
      );
      const qs = writeCitedParams({ ...current, ...patch });
      replaceSearchParams(pathname, new URLSearchParams(qs));
    },
    [pathname, sp],
  );
  return [params, update] as const;
}
