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

## Read agreements

The Read tab on the deals page lists the library's read agreements: subscriptions and the read side of read-and-publish contracts. Read agreements describe only what researchers can read. They never appear in journal search, journal pages, publisher pages, or the publishing deal counts, and the cited literature page is the only analysis that uses them.

Each read agreement names its evidence. `budget_list` agreements come from the library's budget list, and `ezproxy` agreements come from the library's EZproxy platform list, which shows that the library proxies the platform, but it does not show which titles the library subscribes to. An agreement covers cited works through rules: a journal ISSN-L, a single OpenAlex source such as a conference or book series, or a publisher in the OpenAlex lineage limited to certain source types and publication years. A read-and-publish agreement also covers the journal list of its publishing deal.

The agreements live in a reviewed file, `backend/data/read_deals/ut.yaml`, which the `seed_read_deals` job loads. Library holdings in KBART format can later replace the platform-wide rules with title lists.

## Contract text

Several deals publish their contract as a PDF on openaccess.nl. The browser converts those PDFs to text so the terms are readable and searchable without downloading the file. Each deal card and journal deal panel shows a "Contract text" link when a conversion is stored; the text page renders the contract as formatted text, with a link to the original PDF and the conversion date. The search box on the deals page also matches words inside the stored contract texts.

The conversion runs offline with Docling, an open-source PDF parser. The job downloads each contract PDF, converts it, and stores the text with a hash of the PDF it came from, so a renewed contract is converted again on the next run while unchanged ones are skipped. Scanned contracts without a text layer go through OCR. The conversion is a batch job, not a live fetch: newly published contracts appear after the next conversion run. When structured fields from a contract are needed (parties, amounts, dates), GROBID is the better tool; Docling provides the readable prose.

## Human curation and caveats

Library administrators can edit deal periods, status, caps, summaries, participating institutions, and covered journals directly. Manual edits, removed titles, and institutional exclusions survive automated refreshes so upstream updates never erase local decisions.

Keep three limits in mind when using deal information:

- **Refresh timing**: Deal lists depend on periodic updates and manual review, so very recent renewals or mid-year title additions can lag behind publisher announcements.
- **Local agreements**: Institutional deals outside national consortia often lack public journal lists until library staff add them manually.
- **New journals**: Newly launched titles without a registered ISSN-L may temporarily appear uncovered until the global ISSN catalogue picks them up.
