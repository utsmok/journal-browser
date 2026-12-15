import { notFound } from "next/navigation";

/** Unknown multi-segment URLs land here so the 404 renders inside the site
 * chrome (a root not-found.tsx would render without the shell). Static and
 * dynamic routes match first; only genuinely unknown paths reach this page. */
export default function UnknownRoute() {
  notFound();
}
