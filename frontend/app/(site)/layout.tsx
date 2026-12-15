import { getTranslations } from "next-intl/server";

import { SiteFooter } from "@/components/site-footer";
import { AboutUtilityLink, BrandLink, SiteNav } from "@/components/site-nav";
import { ShortlistLink } from "@/components/shortlist/shortlist-link";
import { SiteMenu } from "@/components/site-menu";
import { ThemeToggle } from "@/components/theme-toggle";
import { YearFilterControl } from "@/components/year-filter";
import { FeedbackWidget } from "@/components/feedback/feedback-widget";
import { NavigationProgress } from "@/components/navigation-progress";
import { Seeds } from "@/components/seed";
import { SectionMessages } from "@/i18n/section-messages";
import { type FreshnessResponse, freshnessRequest } from "@/lib/api";
import { qk } from "@/lib/query-keys";
import { requestInst } from "@/lib/request-path";
import { fetchForRender, fetchInstitutions } from "@/lib/server-fetch";

function SiteHeader() {
  return (
    <header className="bg-[var(--secondary)] text-[var(--secondary-foreground)]">
      {/* One bar at every width: from `lg` the nav and utilities sit inline,
          below it they live in the SiteMenu drawer. */}
      <div className="mx-auto flex min-h-14 max-w-screen-2xl items-center justify-between gap-x-3 px-4 py-1 lg:min-h-16 lg:flex-nowrap lg:gap-x-4 lg:py-0">
        <BrandLink />
        <SiteMenu>
          <SiteNav />
          <div className="flex flex-col gap-3 border-t border-white/15 pt-5 lg:flex-row lg:items-center lg:gap-3 lg:border-0 lg:pt-0">
            <YearFilterControl />
            <ShortlistLink />
            <AboutUtilityLink />
            <ThemeToggle />
          </div>
        </SiteMenu>
      </div>
    </header>
  );
}

/** The public site: header, footer, feedback widget, and the seeded shared
 * documents they read. The mapper (app/(mapper)) renders without this shell. */
export default async function SiteLayout({ children }: { children: React.ReactNode }) {
  const inst = await requestInst();
  const [t, institutions, freshness] = await Promise.all([
    getTranslations("common"),
    fetchInstitutions(),
    inst ? fetchForRender<FreshnessResponse>(freshnessRequest(inst)) : null,
  ]);
  return (
    <>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded-[var(--radius)] focus:bg-[var(--card)] focus:px-3 focus:py-2 focus:text-sm focus:shadow-md"
      >
        {t("skipToContent")}
      </a>
      {/* Seeded above the header: the shell reads the institution
          directory and the institution's freshness (site meta, footer
          update notice), and a boundary below it would hydrate after
          the header had already started its own fetches. */}
      <Seeds
        entries={[
          { queryKey: qk.institutions(), data: institutions },
          { queryKey: qk.freshness(inst), data: freshness },
        ]}
      >
        {/* The shell (header, footer, shared widgets) reads only "common";
          each section layout adds its own namespaces around its pages. */}
        <SectionMessages>
          <NavigationProgress />
          <SiteHeader />
          <main id="main" className="flex-1">
            {children}
            {/* In the flow on phones and tablets, so it never covers content;
              a floating button from lg. */}
            <FeedbackWidget />
          </main>
          <SiteFooter />
        </SectionMessages>
      </Seeds>
    </>
  );
}
