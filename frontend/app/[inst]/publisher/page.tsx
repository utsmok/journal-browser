import PublishersPageClient from "./page-client";

/** The directory renders its chrome immediately; the list, facet counts and
 * portfolio card load in the browser (page-client). The saved year lens
 * rides in on the jb-year-range cookie, so the first fetch is already
 * scoped — seeding here could only produce keys without it. */
export default function PublishersPage() {
  return <PublishersPageClient />;
}
