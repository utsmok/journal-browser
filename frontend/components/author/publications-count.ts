import type { AuthorProfile } from "@/lib/api";

/** The count on the Publications card. The API lists at most 200 works plus
 * the author's books and sends no total for the list, so a cut list shows the
 * works counted in every year of the range as a lower bound. */
export function publicationsCount(profile: Pick<AuthorProfile, "works" | "oa_by_year">) {
  const listed = profile.works.length;
  if (listed < 200) return listed;
  const works = profile.oa_by_year.reduce((sum, year) => sum + year.total, 0);
  return `${Math.max(works, listed).toLocaleString("en")}+`;
}
