import type { Metadata } from "next";

import { UsageSection } from "@/components/admin/sections/usage-section";
import { adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata(): Promise<Metadata> {
  return adminPageMetadata("usage.title");
}

export default function AdminUsagePage() {
  return <UsageSection />;
}
