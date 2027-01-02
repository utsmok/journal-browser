import type { Metadata } from "next";

import { AuditSection } from "@/components/admin/sections/audit-section";
import { type InstRoute, adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  return adminPageMetadata("audit.title", inst);
}

export default function InstAdminAuditPage() {
  return <AuditSection />;
}
