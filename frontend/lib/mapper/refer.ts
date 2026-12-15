/** The institution a new mapper project defaults to: the `?inst=` query
 * parameter of the mapper link wins, then the first path segment of the
 * page the user came from (an institution page like /utwente/authors).
 * Only codes in the hosted directory are accepted. */
export function referredInstitution(
  search: string | null,
  referrer: string | null,
  codes: string[],
): string | null {
  if (search) {
    const inst = new URLSearchParams(search).get("inst");
    if (inst && codes.includes(inst)) return inst;
  }
  if (referrer) {
    try {
      const segment = new URL(referrer).pathname.split("/").filter(Boolean)[0];
      if (segment && segment !== "mapper" && codes.includes(segment)) return segment;
    } catch {
      // A referrer without a parseable URL gives no institution.
    }
  }
  return null;
}
