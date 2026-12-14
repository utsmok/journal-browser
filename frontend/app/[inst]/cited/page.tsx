import { notFound } from "next/navigation";

import { fetchInstitutions } from "@/lib/server-fetch";

import CitedPageClient from "./page-client";

type CitedRoute = { params: Promise<{ inst: string }> };

/** The cited literature page exists only where the institution has switched
 * the feature on; any other address is a 404. The directory read is deduped
 * with app/[inst]/layout (same request cache); the summary, publisher
 * tables and charts load in the browser (page-client). */
export default async function CitedPage({ params }: CitedRoute) {
  const { inst } = await params;
  const row = (await fetchInstitutions())?.find((candidate) => candidate.code === inst);
  if (!row?.cited_works_enabled) notFound();
  return <CitedPageClient />;
}
