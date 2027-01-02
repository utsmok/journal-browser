import type { Metadata } from "next";

import { UsageSection } from "@/components/admin/sections/usage-section";
import { type InstRoute, adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  return adminPageMetadata("usage.title", inst);
}

export default function InstAdminUsagePage() {
  return <UsageSection />;
}
