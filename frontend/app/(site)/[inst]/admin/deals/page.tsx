import type { Metadata } from "next";

import { DealsSection } from "@/components/admin/sections/deals-section";
import { type InstRoute, adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  return adminPageMetadata("deals.title", inst);
}

export default async function InstAdminDealsPage({ params }: InstRoute) {
  const { inst } = await params;
  return <DealsSection basePath={`/${inst}/admin`} />;
}
