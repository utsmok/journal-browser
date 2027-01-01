import type { Metadata } from "next";

import { RunsSection } from "@/components/admin/sections/runs-section";
import { adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata(): Promise<Metadata> {
  return adminPageMetadata("runs.title");
}

export default function AdminRunsPage() {
  return <RunsSection basePath="/admin" />;
}
