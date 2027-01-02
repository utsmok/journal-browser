import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { NextIntlClientProvider } from "next-intl";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "@testing-library/jest-dom/vitest";

import SiteErrorPage from "@/app/(site)/error";
import { generateMetadata as siteNotFoundMetadata } from "@/app/(site)/not-found";
import RootNotFound, { generateMetadata as rootNotFoundMetadata } from "@/app/not-found";
import { generateMetadata as citedMetadata } from "@/app/(site)/[inst]/cited/page";
import { generateMetadata as adminDashboardMeta } from "@/app/(site)/admin/page";
import { generateMetadata as adminAuditMeta } from "@/app/(site)/admin/audit/page";
import { generateMetadata as adminDealsMeta } from "@/app/(site)/admin/deals/page";
import { generateMetadata as adminFeedbackMeta } from "@/app/(site)/admin/feedback/page";
import { generateMetadata as adminIdentitiesMeta } from "@/app/(site)/admin/identities/page";
import { generateMetadata as adminInstitutionsMeta } from "@/app/(site)/admin/institutions/page";
import { generateMetadata as adminRunsMeta } from "@/app/(site)/admin/runs/page";
import { generateMetadata as adminSettingsMeta } from "@/app/(site)/admin/settings/page";
import { generateMetadata as adminUsageMeta } from "@/app/(site)/admin/usage/page";
import { generateMetadata as adminWorkIdentitiesMeta } from "@/app/(site)/admin/work-identities/page";
import { generateMetadata as instAdminDashboardMeta } from "@/app/(site)/[inst]/admin/page";
import { generateMetadata as instAdminAuditMeta } from "@/app/(site)/[inst]/admin/audit/page";
import { generateMetadata as instAdminDealsMeta } from "@/app/(site)/[inst]/admin/deals/page";
import { generateMetadata as instAdminDiscrepanciesMeta } from "@/app/(site)/[inst]/admin/discrepancies/page";
import { generateMetadata as instAdminFeedbackMeta } from "@/app/(site)/[inst]/admin/feedback/page";
import { generateMetadata as instAdminIdentitiesMeta } from "@/app/(site)/[inst]/admin/identities/page";
import { generateMetadata as instAdminInstitutionsMeta } from "@/app/(site)/[inst]/admin/institutions/page";
import { generateMetadata as instAdminRunsMeta } from "@/app/(site)/[inst]/admin/runs/page";
import { generateMetadata as instAdminUsageMeta } from "@/app/(site)/[inst]/admin/usage/page";
import { generateMetadata as instAdminWorkIdentitiesMeta } from "@/app/(site)/[inst]/admin/work-identities/page";
import { AdminShell } from "@/components/admin/admin-shell";
import { BrandLink, SiteNav } from "@/components/site-nav";
import admin from "@/messages/en/admin.json";
import cited from "@/messages/en/cited.json";
import common from "@/messages/en/common.json";

let currentPathname = "/ut/cited";

vi.mock("next/link", () => ({
  useLinkStatus: () => ({ pending: false }),
  default: ({
    href,
    children,
    ...rest
  }: {
    href: string;
    children: ReactNode;
    [key: string]: unknown;
  }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

vi.mock("next/image", () => ({
  default: ({
    alt,
    priority: _priority,
    ...rest
  }: {
    alt: string;
    priority?: boolean;
    [key: string]: unknown;
  }) => (
    // eslint-disable-next-line @next/next/no-img-element
    <img alt={alt} {...rest} />
  ),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => currentPathname,
  notFound: vi.fn(),
}));

vi.mock("next-intl/server", () => ({
  getTranslations: async (namespace: string) => {
    const catalogs: Record<string, Record<string, unknown>> = { admin, cited, common };
    const root = catalogs[namespace] ?? {};
    const resolve = (key: string) =>
      key.split(".").reduce<unknown>((acc, part) => (acc as Record<string, unknown>)?.[part], root);
    const t = ((key: string, values?: Record<string, string>) => {
      let text = String(resolve(key) ?? key);
      if (values) {
        for (const [k, v] of Object.entries(values)) {
          text = text.replaceAll(`{${k}}`, v);
        }
      }
      return text;
    }) as ((key: string, values?: Record<string, string>) => string) & {
      rich: (key: string, values?: Record<string, unknown>) => string;
    };
    t.rich = (key: string) => String(resolve(key) ?? key);
    return t;
  },
}));

vi.mock("@/lib/server-fetch", () => ({
  institutionShortName: async (inst: string) => (inst === "ut" ? "UT" : inst.toUpperCase()),
  fetchInstitutions: async () => [{ code: "ut", short_name: "UT", cited_works_enabled: true }],
}));

vi.mock("@/hooks/use-api", () => ({
  useInstitutionsDirectory: () => ({
    data: [
      { code: "ut", name: "University of Twente", short_name: "UT", cited_works_enabled: true },
      {
        code: "uva",
        name: "University of Amsterdam",
        short_name: "UvA",
        cited_works_enabled: false,
      },
    ],
  }),
}));

vi.mock("@/hooks/use-institution", () => ({
  useInstitutionRow: () => ({
    code: "ut",
    name: "University of Twente",
    short_name: "UT",
    cited_works_enabled: true,
  }),
}));

vi.mock("@/hooks/use-site-meta", () => ({
  useSiteMeta: () => ({
    name: "University of Twente",
    short: "UT",
    libraryUrl: "https://example.org",
    oaGuideUrl: "https://example.org",
    supportEmail: "oa@example.org",
    adminContact: null,
    researchPortalUrl: "https://example.org",
  }),
}));

beforeEach(() => {
  currentPathname = "/ut/cited";
  document.title = "";
});

afterEach(() => {
  cleanup();
});

describe("Semantic landmarks", () => {
  it("renders AdminShell without a nested <main> landmark", () => {
    const { container } = render(
      <NextIntlClientProvider locale="en" messages={{ admin, common }}>
        <AdminShell onSignOut={() => {}}>
          <p>Admin content</p>
        </AdminShell>
      </NextIntlClientProvider>,
    );
    expect(container.querySelectorAll("main")).toHaveLength(0);
  });

  it("wraps root app/not-found.tsx in a single <main id='main'> landmark", async () => {
    const element = await RootNotFound();
    const { container } = render(element);
    const mains = container.querySelectorAll("main");
    expect(mains).toHaveLength(1);
    expect(mains[0]).toHaveAttribute("id", "main");
  });
});

describe("Route metadata and error page title", () => {
  it("exports descriptive titles for 404, cited, and all Admin routes", async () => {
    const rootNf = await rootNotFoundMetadata();
    const siteNf = await siteNotFoundMetadata();
    expect(rootNf.title).toBe(common.notFound.title);
    expect(siteNf.title).toBe(common.notFound.title);

    const citedMeta = await citedMetadata({ params: Promise.resolve({ inst: "ut" }) });
    expect(citedMeta.title).toBe(cited.title);

    const globalAdminTitles = await Promise.all([
      adminDashboardMeta(),
      adminAuditMeta(),
      adminDealsMeta(),
      adminFeedbackMeta(),
      adminIdentitiesMeta(),
      adminInstitutionsMeta(),
      adminRunsMeta(),
      adminSettingsMeta(),
      adminUsageMeta(),
      adminWorkIdentitiesMeta(),
    ]);
    const globalTitleStrings = globalAdminTitles.map((m) => String(m.title));
    expect(new Set(globalTitleStrings).size).toBe(globalTitleStrings.length);
    for (const meta of globalAdminTitles) {
      expect(String(meta.title)).toContain("Admin");
      expect(meta.robots).toEqual({ index: false, follow: false });
    }

    const instParams = { params: Promise.resolve({ inst: "ut" }) };
    const instAdminTitles = await Promise.all([
      instAdminDashboardMeta(instParams),
      instAdminAuditMeta(instParams),
      instAdminDealsMeta(instParams),
      instAdminDiscrepanciesMeta(instParams),
      instAdminFeedbackMeta(instParams),
      instAdminIdentitiesMeta(instParams),
      instAdminInstitutionsMeta(instParams),
      instAdminRunsMeta(instParams),
      instAdminUsageMeta(instParams),
      instAdminWorkIdentitiesMeta(instParams),
    ]);
    const instTitleStrings = instAdminTitles.map((m) => String(m.title));
    expect(new Set(instTitleStrings).size).toBe(instTitleStrings.length);
    for (const meta of instAdminTitles) {
      expect(String(meta.title)).toContain("UT Admin");
      expect(meta.robots).toEqual({ index: false, follow: false });
    }
  });

  it("sets document.title on mount in (site)/error.tsx", () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    render(
      <NextIntlClientProvider locale="en" messages={{ common }}>
        <SiteErrorPage error={new Error("boom")} reset={() => {}} />
      </NextIntlClientProvider>,
    );
    expect(document.title).toBe("Something went wrong | OJB");
    errorSpy.mockRestore();
  });
});

describe("SiteNav aria-current='page'", () => {
  it("sets aria-current='page' on the active DataExplorerMenu link", () => {
    currentPathname = "/ut/cited";
    render(
      <NextIntlClientProvider locale="en" messages={{ common }}>
        <SiteNav />
      </NextIntlClientProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: common.nav.dataExplorer }));
    const citedLinks = screen.getAllByRole("link", {
      name: new RegExp(common.nav.dataExplorerCited),
    });
    const dropdownCitedLink = citedLinks.find(
      (el) =>
        el.getAttribute("href") === "/ut/cited" &&
        el.textContent?.includes(common.nav.dataExplorerCitedDesc),
    );
    expect(dropdownCitedLink).toHaveAttribute("aria-current", "page");

    const partnersLinks = screen.getAllByRole("link", {
      name: new RegExp(common.nav.dataExplorerPartners),
    });
    const dropdownPartnersLink = partnersLinks.find(
      (el) =>
        el.getAttribute("href") === "/ut/collaborations" &&
        el.textContent?.includes(common.nav.dataExplorerPartnersDesc),
    );
    expect(dropdownPartnersLink).not.toHaveAttribute("aria-current");
  });

  it("sets aria-current='page' on the active institution in InstitutionSwitcher", () => {
    currentPathname = "/ut/cited";
    render(
      <NextIntlClientProvider locale="en" messages={{ common }}>
        <BrandLink />
      </NextIntlClientProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: `${common.nav.switchInstitution} (UT)` }));
    const activeInstLink = screen.getByRole("link", { name: /University of Twente/i });
    const inactiveInstLink = screen.getByRole("link", { name: /University of Amsterdam/i });
    expect(activeInstLink).toHaveAttribute("aria-current", "page");
    expect(inactiveInstLink).not.toHaveAttribute("aria-current");
  });
});
