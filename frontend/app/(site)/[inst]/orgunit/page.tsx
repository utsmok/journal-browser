import OrgUnitPageClient from "./page-client";

/** The directory renders its chrome immediately; the list and facet counts
 * load in the browser (page-client). The saved year lens rides in on the
 * jb-year-range cookie, so the first fetch is already scoped. */
export default function OrgUnitListPage() {
  return <OrgUnitPageClient />;
}
