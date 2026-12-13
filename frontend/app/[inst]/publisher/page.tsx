import { Seeds } from "@/components/seed";
import {
  type BibliodiversityResponse,
  type PublisherSearchResponse,
  bibliodiversityRequest,
  publishersRequest,
} from "@/lib/api";
import { type InstRoute, type RouteSearchParams, urlSearchParams } from "@/lib/page-meta";
import { qk } from "@/lib/query-keys";
import { fetchForRender } from "@/lib/server-fetch";

import PublishersPageClient from "./page-client";
import { publisherDirectoryParams } from "./params";

type PublishersRoute = InstRoute & { searchParams: RouteSearchParams };

/** Seeds the publisher directory list (facets ride along in the response)
 * and, on the unfiltered directory, the publishing-portfolio card, so the
 * server HTML carries them and the browser finds them instead of
 * refetching. The site meta the page also reads is seeded by
 * app/[inst]/layout. */
export default async function PublishersPage({ params, searchParams }: PublishersRoute) {
  const { inst } = await params;
  const sp = await urlSearchParams(searchParams);
  // The year lens hydrates after mount, so the first client render runs
  // over the full data window; the seed uses the same empty range.
  const { params: directory } = publisherDirectoryParams(sp);
  // The portfolio card renders without filters only; seed it exactly
  // there (no URL params), so filtered visits skip the fetch.
  const pristine = [...sp.keys()].length === 0;
  const [list, biblio] = await Promise.all([
    fetchForRender<PublisherSearchResponse>(publishersRequest(inst, directory)),
    pristine ? fetchForRender<BibliodiversityResponse>(bibliodiversityRequest(inst)) : null,
  ]);
  return (
    <Seeds
      entries={[
        { queryKey: qk.publishers(inst, directory), data: list },
        { queryKey: qk.bibliodiversity(inst), data: biblio },
      ]}
    >
      <PublishersPageClient />
    </Seeds>
  );
}
