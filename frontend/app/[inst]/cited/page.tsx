import { notFound } from "next/navigation";

import {
  citedView,
  completeRange,
  defaultCitingWindow,
  readCitedParams,
} from "@/components/cited/cited-params";
import { Seeds } from "@/components/seed";
import {
  citedPublishersRequest,
  citedSummaryRequest,
  type CitedPublishersResponse,
  type CitedSummaryResponse,
} from "@/lib/api";
import { type RouteSearchParams, urlSearchParams } from "@/lib/page-meta";
import { qk } from "@/lib/query-keys";
import { fetchForRender, fetchInstitutions } from "@/lib/server-fetch";

import CitedPageClient from "./page-client";

type CitedRoute = {
  params: Promise<{ inst: string }>;
  searchParams: RouteSearchParams;
};

/** The cited literature page exists only where the institution has switched
 * the feature on; any other address is a 404. */
export default async function CitedPage({ params, searchParams }: CitedRoute) {
  const { inst } = await params;
  const row = (await fetchInstitutions())?.find((candidate) => candidate.code === inst);
  if (!row?.cited_works_enabled) notFound();

  const cited = readCitedParams(await urlSearchParams(searchParams));
  const completeMax = new Date().getFullYear() - 1;
  const defaultCy = defaultCitingWindow(cited.tab, completeMax, undefined, cited.filters.partial);
  const effectiveFilters = {
    ...cited.filters,
    cy: completeRange(cited.filters.cy ?? defaultCy, completeMax, cited.filters.partial),
  };
  const summaryPromise = fetchForRender<CitedSummaryResponse>(
    citedSummaryRequest(inst, effectiveFilters, cited.unit),
  );
  const publishersPromise =
    citedView(cited) === "publishers"
      ? fetchForRender<CitedPublishersResponse>(
          citedPublishersRequest(inst, effectiveFilters, cited.unit, {
            sort: cited.sort,
            dir: cited.dir,
          }),
        )
      : Promise.resolve(undefined);

  const [summary, publishers] = await Promise.all([summaryPromise, publishersPromise]);
  const entries: { queryKey: readonly unknown[]; data: unknown }[] = [
    { queryKey: qk.citedSummary(inst, effectiveFilters, cited.unit), data: summary },
  ];
  if (citedView(cited) === "publishers" && publishers !== undefined) {
    entries.push({
      queryKey: qk.citedPublishers(inst, effectiveFilters, cited.unit, {
        sort: cited.sort,
        dir: cited.dir,
      }),
      data: publishers,
    });
  }

  return (
    <Seeds entries={entries}>
      <CitedPageClient />
    </Seeds>
  );
}
