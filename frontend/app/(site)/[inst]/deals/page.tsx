import { type InstRoute, type RouteSearchParams, urlSearchParams } from "@/lib/page-meta";

import DealsPageClient from "./page-client";

/** `?tab=read` (or `archive`) opens that tab, so other pages can link to
 * it. The deal lists load in the browser (page-client). */
export default async function DealsPage({
  searchParams,
}: InstRoute & { searchParams: RouteSearchParams }) {
  const tab = (await urlSearchParams(searchParams)).get("tab");
  const initialTab = tab === "read" || tab === "archive" ? tab : "current";
  return <DealsPageClient initialTab={initialTab} />;
}
