import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { SectionMessages } from "@/i18n/section-messages";
import type { InstRoute } from "@/lib/page-meta";

/**
 * The public source-disagreement report. No page links here on purpose:
 * the address is shared by hand, crawlers are kept off with the robots
 * metadata below and the X-Robots-Tag header in next.config, and the
 * route stays out of the sitemap and robots.txt.
 */
export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const [{ inst }, t] = await Promise.all([params, getTranslations("discrepancies")]);
  return { title: `${t("meta.title")} · ${inst}`, robots: { index: false, follow: false } };
}

export default function DiscrepanciesLayout({ children }: { children: React.ReactNode }) {
  return <SectionMessages namespaces={["discrepancies"]}>{children}</SectionMessages>;
}
