import { notFound } from "next/navigation";

import { fetchInstitutions } from "@/lib/server-fetch";

import CitedPageClient from "./page-client";

/** The cited literature page exists only where the institution has switched
 * the feature on; any other address is a 404. */
export default async function CitedPage({ params }: { params: Promise<{ inst: string }> }) {
  const { inst } = await params;
  const row = (await fetchInstitutions())?.find((candidate) => candidate.code === inst);
  if (!row?.cited_works_enabled) notFound();
  return <CitedPageClient />;
}
