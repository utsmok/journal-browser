import type { Metadata } from "next";

import { IdentitiesSection } from "@/components/admin/sections/identities-section";
import { adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata(): Promise<Metadata> {
  return adminPageMetadata("identities.title");
}

export default function AdminIdentitiesPage() {
  return <IdentitiesSection />;
}
