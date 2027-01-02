import type { Metadata } from "next";

import { InstitutionsSection } from "@/components/admin/sections/institutions-section";
import { type InstRoute, adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  return adminPageMetadata("institutions.title", inst);
}

export default async function InstAdminInstitutionsPage({ params }: InstRoute) {
  const { inst } = await params;
  return <InstitutionsSection inst={inst} />;
}
