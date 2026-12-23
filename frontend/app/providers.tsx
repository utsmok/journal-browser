"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import * as React from "react";

import { UsageTracker } from "@/components/usage-tracker";
import { type SiteFallback, SiteMetaContext } from "@/hooks/site-fallback";
import { YearFilterProvider } from "@/hooks/use-year-filter";
import { type StoredRanges } from "@/lib/year-range-cookie";

export function Providers({
  children,
  siteFallback,
  initialYearRanges,
}: {
  children: React.ReactNode;
  siteFallback: SiteFallback;
  /** The visitor's saved year lens, read from the cookie by the root
   * layout so the first fetch is already scoped. */
  initialYearRanges?: StoredRanges;
}) {
  const [client] = React.useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 5 * 60_000,
            // A server-side timer keeps each finished request's data in memory.
            gcTime: typeof window === "undefined" ? Infinity : 15 * 60_000,
            // Data changes nightly and during a first boot; a tab opened before
            // a harvest finished must pick up the new lists when the user returns.
            refetchOnWindowFocus: true,
            retry: 1,
            placeholderData: (data: unknown) => data, // keepPreviousData for lists
          },
        },
      }),
  );
  return (
    <SiteMetaContext.Provider value={siteFallback}>
      <QueryClientProvider client={client}>
        <YearFilterProvider initialRanges={initialYearRanges}>
          <UsageTracker />
          {children}
        </YearFilterProvider>
      </QueryClientProvider>
    </SiteMetaContext.Provider>
  );
}
