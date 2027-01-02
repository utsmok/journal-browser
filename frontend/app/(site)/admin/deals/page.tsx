import type { Metadata } from "next";

import { DealsSection } from "@/components/admin/sections/deals-section";
import { adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata(): Promise<Metadata> {
  return adminPageMetadata("deals.title");
}

export default function AdminDealsPage() {
  return <DealsSection />;
}
