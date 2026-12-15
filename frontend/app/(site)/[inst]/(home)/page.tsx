import * as React from "react";

import { JournalsLanding } from "@/components/search/journals-landing";

/**
 * The landing paints immediately: header, search bar, filter panel and a
 * result skeleton render on the server, and the search, facets and deals
 * queries fill in as they arrive. Seeding them here would block the server
 * render on fetches the browser can only reuse when its query keys match —
 * they depend on the year lens and funder preference, which hydrate after
 * mount — so the work was wasted whenever they did not.
 */
export default function HomePage() {
  return (
    <React.Suspense fallback={null}>
      <JournalsLanding initialView="browse" />
    </React.Suspense>
  );
}
