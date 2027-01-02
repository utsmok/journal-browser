import type { Metadata } from "next";

import { WorkIdentitiesSection } from "@/components/admin/sections/work-identities-section";
import { type InstRoute, adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  return adminPageMetadata("workIdentities.title", inst);
}

export default async function InstAdminWorkIdentitiesPage({ params }: InstRoute) {
  const { inst } = await params;
  return <WorkIdentitiesSection inst={inst} />;
}
