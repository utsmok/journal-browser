import type { Metadata } from "next";

import { DiscrepanciesSection } from "@/components/admin/sections/discrepancies-section";
import { type InstRoute, adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  return adminPageMetadata("discrepancies.title", inst);
}

export default async function InstAdminDiscrepanciesPage({ params }: InstRoute) {
  const { inst } = await params;
  return <DiscrepanciesSection inst={inst} />;
}
