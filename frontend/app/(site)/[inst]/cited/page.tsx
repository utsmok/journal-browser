import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { type InstRoute, instPage, pageContext } from "@/lib/page-meta";
import { fetchInstitutions } from "@/lib/server-fetch";

import CitedPageClient from "./page-client";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  const { t, short } = await pageContext(inst, "cited");
  return { title: t("title"), ...instPage(inst, "/cited", t("intro", { inst: short })) };
}

/** The cited literature page exists only where the institution has switched
 * the feature on; any other address is a 404. The directory read is deduped
 * with app/[inst]/layout (same request cache); the summary, publisher
 * tables and charts load in the browser (page-client). */
export default async function CitedPage({ params }: InstRoute) {
  const { inst } = await params;
  const row = (await fetchInstitutions())?.find((candidate) => candidate.code === inst);
  if (!row?.cited_works_enabled) notFound();
  return <CitedPageClient />;
}
