import type { Metadata } from "next";

import { AuditSection } from "@/components/admin/sections/audit-section";
import { adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata(): Promise<Metadata> {
  return adminPageMetadata("audit.title");
}

export default function AdminAuditPage() {
  return <AuditSection />;
}
