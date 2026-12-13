import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { SectionMessages } from "@/i18n/section-messages";
import { type InstRoute, instPage, pageContext } from "@/lib/page-meta";

export async function generateMetadata({ params }: InstRoute): Promise<Metadata> {
  const { inst } = await params;
  const { t, short } = await pageContext(inst, "deals");
  // The shared template, carried down so the contract page keeps the site
  // suffix: setting a plain title here would drop the root template for
  // everything below this layout. The root template still suffixes this
  // segment's own default.
  const tc = await getTranslations("common");
  return {
    title: { default: t("meta.title"), template: tc("appTitleTemplate") },
    ...instPage(inst, "/deals", t("meta.description", { inst: short })),
  };
}

export default function DealsLayout({ children }: { children: React.ReactNode }) {
  return (
    <SectionMessages namespaces={["deals", "docs", "journals", "search"]}>
      {children}
    </SectionMessages>
  );
}
