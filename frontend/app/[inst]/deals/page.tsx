import { Seeds } from "@/components/seed";
import { type DealOut, dealsRequest } from "@/lib/api";
import { type InstRoute, type RouteSearchParams, urlSearchParams } from "@/lib/page-meta";
import { qk } from "@/lib/query-keys";
import { fetchForRender } from "@/lib/server-fetch";

import DealsPageClient from "./page-client";

/** Seeds both lists, so the server HTML carries the cards and the tab badges.
 * `?tab=read` (or `archive`) opens that tab, so other pages can link to it. */
export default async function DealsPage({
  params,
  searchParams,
}: InstRoute & { searchParams: RouteSearchParams }) {
  const { inst } = await params;
  const tab = (await urlSearchParams(searchParams)).get("tab");
  const initialTab = tab === "read" || tab === "archive" ? tab : "current";
  const [current, archive] = await Promise.all([
    fetchForRender<DealOut[]>(dealsRequest(inst, "current")),
    fetchForRender<DealOut[]>(dealsRequest(inst, "archive")),
  ]);
  return (
    <Seeds
      entries={[
        { queryKey: qk.deals(inst, "current"), data: current },
        { queryKey: qk.deals(inst, "archive"), data: archive },
      ]}
    >
      <DealsPageClient initialTab={initialTab} />
    </Seeds>
  );
}
