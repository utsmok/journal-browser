import CollaborationsPageClient from "./page-client";

/** The page renders its chrome immediately; the partner list, overview and
 * facet counts load in the browser (page-client), and the map stays
 * client-side as before. The saved year lens rides in on the
 * jb-year-range cookie, so the first fetch is already scoped. */
export default function CollaborationsPage() {
  return <CollaborationsPageClient />;
}
