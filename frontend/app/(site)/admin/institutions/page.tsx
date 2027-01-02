import type { Metadata } from "next";

import { InstitutionsSection } from "@/components/admin/sections/institutions-section";
import { adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata(): Promise<Metadata> {
  return adminPageMetadata("institutions.title");
}

export default function AdminInstitutionsPage() {
  return <InstitutionsSection />;
}
