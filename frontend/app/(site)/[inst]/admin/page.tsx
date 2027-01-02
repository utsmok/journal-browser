import type { Metadata } from "next";

import { OverviewSection } from "@/components/admin/sections/overview-section";
import { type InstRoute, adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  return adminPageMetadata("overview.title", inst);
}

export default async function InstAdminPage({ params }: InstRoute) {
  const { inst } = await params;
  return <OverviewSection inst={inst} basePath={`/${inst}/admin`} />;
}
