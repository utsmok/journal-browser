import type { Metadata } from "next";

import { OverviewSection } from "@/components/admin/sections/overview-section";
import { adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata(): Promise<Metadata> {
  return adminPageMetadata("overview.title");
}

export default function AdminDashboardPage() {
  return <OverviewSection basePath="/admin" />;
}
