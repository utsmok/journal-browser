import type { Metadata } from "next";

import { WorkIdentitiesSection } from "@/components/admin/sections/work-identities-section";
import { adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata(): Promise<Metadata> {
  return adminPageMetadata("workIdentities.title");
}

export default function AdminWorkIdentitiesPage() {
  return <WorkIdentitiesSection />;
}
