import type { Metadata } from "next";

import { IdentitiesSection } from "@/components/admin/sections/identities-section";
import { type InstRoute, adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  return adminPageMetadata("identities.title", inst);
}

export default async function InstAdminIdentitiesPage({ params }: InstRoute) {
  const { inst } = await params;
  return <IdentitiesSection inst={inst} />;
}
