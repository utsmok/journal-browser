# Open access publishing deals

The deals pages show which publishing agreements your institution participates in, which journals each deal covers, and what conditions or annual caps apply. Deal records combine national deal narratives, international agreement registries, and local curation by library staff.

## Where deal information comes from

| Source | Role |
|---|---|
| openaccess.nl | Canonical source for Dutch national agreements, including existence, periods, eligibility terms, annual caps, and contract links |
| cOAlition S JCT and ESAC | Machine-readable journal ISSN lists and ESAC identifiers for reviewed Plan S agreements |
| OA Forward | Registry of institutional agreements outside national consortia, supplying publisher, dates, and reported terms |
| Signed contracts and library curation | Authoritative fallback when an upstream registry contains errors or omits local journal lists |

Absence from the cOAlition S Journal Checker Tool (JCT) never proves that an agreement does not exist. Local university deals and agreements outside Plan S often do not appear in JCT.

## How deals are combined and matched to journals

When openaccess.nl and JCT describe the same national agreement, openaccess.nl stays authoritative for the publisher name, contract period, current or archive status, conditions, caps, and links, while JCT adds the ESAC identifier and journal list. When the two sources disagree on whether an agreement is current or archived, the deal is flagged for human review.

Foreign consortium agreements in JCT stay separate and never merge into Dutch deals. For national openaccess.nl agreements that have no JCT sheet, institutional participation is derived from the agreement text and coverage comes from the publisher's journal list.

Every journal on a deal list matches against the global journal catalogue by normalizing its print or online ISSN to its canonical linking ISSN (ISSN-L). A brand-new journal whose ISSN is not yet in the catalogue stays flagged for curation and does not show as deal-covered until the ISSN map includes it.

An overlap check watches for mismatched spreadsheets across publishers. When an upstream registry links an agreement to another publisher's journal sheet, the browser withholds the mismatched list, keeps the provenance link, and lets library staff load the verified titles from the signed contract.

## Institutional participation and caps

Each hosted institution sees only the agreements it participates in, even when the underlying deal registry is shared across universities. An institution can also attach its own scoped journal list to a shared deal without affecting other institutions.

Annual article caps and eligibility details, such as corresponding-author requirements or eligible article types, are collected from openaccess.nl deal pages. Contract PDFs are linked for human reading and are not parsed automatically. Ambiguous cap wording or missing sections flag the deal for staff review.

When a deal reaches its annual cap, search results and journal finder recommendations reflect the capped status so authors know central funding may no longer be available.

## Publisher lineage and discrepancies

Journals frequently move between publishers or publish under specialist imprints such as LWW under Wolters Kluwer or society imprints under IEEE. The browser uses OpenAlex publisher lineage to group imprints under their top-level parent publisher.

Each deal appears on publisher pages under the parent publisher that dominates its journal list. When a journal's current publisher in OpenAlex differs from the publisher on an active deal, the browser lists it as a discrepancy so library staff can check whether the journal changed hands after the contract began.

## Human curation and caveats

Library administrators can edit deal periods, status, caps, summaries, participating institutions, and covered journals directly. Manual edits, removed titles, and institutional exclusions survive automated refreshes so upstream updates never erase local decisions.

Keep three limits in mind when using deal information:

- **Refresh timing**: Deal lists depend on periodic updates and manual review, so very recent renewals or mid-year title additions can lag behind publisher announcements.
- **Local agreements**: Institutional deals outside national consortia often lack public journal lists until library staff add them manually.
- **New journals**: Newly launched titles without a registered ISSN-L may temporarily appear uncovered until the global ISSN catalogue picks them up.
