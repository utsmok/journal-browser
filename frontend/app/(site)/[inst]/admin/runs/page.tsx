import type { Metadata } from "next";

import { RunsSection } from "@/components/admin/sections/runs-section";
import { type InstRoute, adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  return adminPageMetadata("runs.title", inst);
}

export default async function InstAdminRunsPage({ params }: InstRoute) {
  const { inst } = await params;
  return <RunsSection inst={inst} basePath={`/${inst}/admin`} />;
}
