import type { Metadata } from "next";

import { SettingsSection } from "@/components/admin/sections/settings-section";
import { adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata(): Promise<Metadata> {
  return adminPageMetadata("settings.title");
}

export default function AdminSettingsPage() {
  return <SettingsSection />;
}
