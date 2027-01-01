import type { Metadata } from "next";

import { FeedbackSection } from "@/components/admin/sections/feedback-section";
import { type InstRoute, adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  return adminPageMetadata("feedback.title", inst);
}

export default function InstAdminFeedbackPage() {
  return <FeedbackSection />;
}
