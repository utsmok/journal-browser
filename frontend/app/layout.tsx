import type { Metadata } from "next";
import { Inter, Montserrat } from "next/font/google";
import { getTranslations } from "next-intl/server";
import { cookies } from "next/headers";
import "./globals.css";

import { type SiteFallback } from "@/hooks/site-fallback";
import { YEAR_RANGE_COOKIE, parseStoredYearRanges } from "@/lib/year-range-cookie";
import { SITE_URL } from "@/lib/site-url";
import { Providers } from "./providers";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

const montserrat = Montserrat({
  subsets: ["latin"],
  variable: "--font-montserrat",
  display: "swap",
});

async function getMetadata(): Promise<Metadata> {
  const t = await getTranslations("common");
  return {
    metadataBase: new URL(SITE_URL),
    title: {
      default: t("appTitle"),
      // Next's own %s placeholder stays in the message string.
      template: t("appTitleTemplate"),
    },
    description: t("appDescription"),
    openGraph: {
      type: "website",
      siteName: t("appTitle"),
      images: [{ url: "/og-image.png", width: 1200, height: 630, alt: t("appTitle") }],
    },
    // Title, description and image carry over from openGraph.
    twitter: { card: "summary_large_image" },
  };
}

export const generateMetadata = getMetadata;

// Runtime env (same JB_* vars the backend reads) so the server render
// already names this stack's institution instead of flashing the Twente
// default until /meta hydrates. force-dynamic: a build-time prerender would
// bake the image-build environment instead.
export const dynamic = "force-dynamic";

const SITE_FALLBACK: SiteFallback = {
  name: process.env.JB_INSTITUTION_NAME ?? "University of Twente",
  short: process.env.JB_INSTITUTION_SHORT ?? "Twente",
  libraryUrl: process.env.JB_LIBRARY_URL ?? "https://www.utwente.nl/library",
  oaGuideUrl:
    process.env.JB_OA_GUIDE_URL ??
    "https://www.utwente.nl/en/service-portal/university-library/publication-archiving/open-access",
  supportEmail: process.env.JB_SUPPORT_EMAIL ?? "open-access@utwente.nl",
  adminContact: process.env.JB_ADMIN_CONTACT || null,
  researchPortalUrl: process.env.JB_RESEARCH_PORTAL_URL ?? "https://research.utwente.nl",
};

// Runs before first paint: no flash of the wrong theme on reload.
const THEME_SCRIPT = `(function(){try{var m=localStorage.getItem("jb-theme");if(m!=="light"&&m!=="dark")m="system";var d=m==="dark"||(m==="system"&&window.matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.classList.toggle("dark",d);}catch(e){}})();`;

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // The saved publication-year lens rides on a cookie, so the first client
  // render fetches with the visitor's span instead of a wasted unscoped one
  // (see YearFilterProvider for the localStorage back-compat path).
  const initialYearRanges = parseStoredYearRanges((await cookies()).get(YEAR_RANGE_COOKIE)?.value);
  return (
    <html lang="en" className={`${inter.variable} ${montserrat.variable}`} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body className="flex min-h-screen flex-col font-sans antialiased">
        {/* The site chrome lives in app/(site)/layout.tsx; the mapper group
            renders full screen without it. */}
        <Providers siteFallback={SITE_FALLBACK} initialYearRanges={initialYearRanges}>
          {children}
        </Providers>
      </body>
    </html>
  );
}
