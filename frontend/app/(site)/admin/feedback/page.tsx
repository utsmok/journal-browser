import type { Metadata } from "next";

import { FeedbackSection } from "@/components/admin/sections/feedback-section";
import { adminPageMetadata } from "@/lib/page-meta";

export async function generateMetadata(): Promise<Metadata> {
  return adminPageMetadata("feedback.title");
}

export default function AdminFeedbackPage() {
  return <FeedbackSection />;
}
