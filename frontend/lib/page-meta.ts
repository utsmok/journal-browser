import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { institutionShortName } from "@/lib/server-fetch";

/** Route props of a page nested under one institution segment. */
export type InstRoute = { params: Promise<{ inst: string }> };

/** Next's searchParams prop of a page route. */
export type RouteSearchParams = Promise<Record<string, string | string[] | undefined>>;

/**
 * A page's searchParams as the URLSearchParams its client component reads
 * through useSearchParams(), so one pure URL parser serves the server seed
 * and the browser render alike.
 */
export async function urlSearchParams(searchParams: RouteSearchParams): Promise<URLSearchParams> {
  const out = new URLSearchParams();
  for (const [key, value] of Object.entries(await searchParams)) {
    if (value === undefined) continue;
    for (const item of Array.isArray(value) ? value : [value]) out.append(key, item);
  }
  return out;
}

/**
 * Messages of a page section and the short name of its institution, loaded
 * together for the page's title and description.
 */
export async function pageContext(inst: string, namespace: string) {
  const [t, short] = await Promise.all([getTranslations(namespace), institutionShortName(inst)]);
  return { t, short };
}

/**
 * Metadata of a page that belongs to one institution: its own description
 * (which names the institution) and a canonical link to the page's path. The
 * path carries no query string, so filter and paging variants of the page
 * share one indexed URL.
 */
export function instPage(inst: string, path: string, description: string | undefined): Metadata {
  return {
    ...(description && { description }),
    alternates: { canonical: `/${inst}${path}` },
  };
}

/**
 * Metadata of a detail page: the document's title and description. A value
 * that is missing (the backend did not deliver the document) is left out, so
 * the page keeps the section title and the site description. Next drops an
 * inherited field when a layout sets it to undefined.
 */
export function docPage(
  inst: string,
  path: string,
  doc: { title?: string; description?: string },
): Metadata {
  return { ...instPage(inst, path, doc.description), ...(doc.title && { title: doc.title }) };
}

/** Valid section title keys in `messages/en/admin.json` for admin subpage metadata. */
export type AdminSectionTitleKey =
  | "overview.title"
  | "audit.title"
  | "deals.title"
  | "discrepancies.title"
  | "feedback.title"
  | "identities.title"
  | "institutions.title"
  | "runs.title"
  | "settings.title"
  | "usage.title"
  | "workIdentities.title";

/**
 * Metadata for an Admin page or subpage: descriptive section title scoped to
 * Admin (and the institution when rendered under `/[inst]/admin`), with
 * search indexing disabled.
 */
export async function adminPageMetadata(
  sectionKey: AdminSectionTitleKey,
  inst?: string,
): Promise<Metadata> {
  const tAdmin = await getTranslations("admin");
  const short = inst ? await institutionShortName(inst) : undefined;
  const section = tAdmin(sectionKey);
  const title = short
    ? tAdmin("meta.sectionTitleInst", { section, inst: short })
    : tAdmin("meta.sectionTitle", { section });
  return { title, robots: { index: false, follow: false } };
}

/** Metadata for 404 not-found routes. */
export async function notFoundMetadata(): Promise<Metadata> {
  const t = await getTranslations("common");
  return { title: t("notFound.title"), robots: { index: false, follow: false } };
}
