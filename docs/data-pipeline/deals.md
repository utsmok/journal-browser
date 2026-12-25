# Open access publishing deals

The deals pages list the publishing agreements your institution takes part in, the journals each agreement covers, and its conditions and yearly caps. The records come from the Dutch national agreement pages, international registries of agreements, and corrections by library staff.

## Where deal information comes from

| Source | What the browser takes from it |
|---|---|
| openaccess.nl | The Dutch national agreements: which exist, their periods, who can use them, yearly caps, and links to contracts |
| cOAlition S Journal Checker Tool (JCT) and ESAC | ISSN lists of the journals in agreements that Plan S has reviewed, and their ESAC IDs |
| OA Forward | Agreements that an institution signed on its own, outside a national consortium, with publisher, dates, and reported terms |
| Signed contracts and library staff | Corrections when a registry is wrong, and journal lists that no registry has |

An agreement that is missing from JCT can still exist. JCT often lacks agreements that a single university signed and agreements outside Plan S.

## How deals are combined and matched to journals

When openaccess.nl and JCT describe the same Dutch agreement, openaccess.nl decides the publisher name, contract period, current or archived status, conditions, caps, and links. JCT adds the ESAC ID and the journal list. When the two sources disagree about whether an agreement is current, the deal is marked for review by library staff.

Agreements of foreign consortia in JCT stay separate and never merge into Dutch deals. When a Dutch agreement has no journal list in JCT, the browser reads the participating institutions from the agreement text and takes the journals from the publisher's own list.

Each journal on a deal list is matched to the catalogue by converting its print or online ISSN to its linking ISSN (ISSN-L). A new journal whose ISSN isn't in the catalogue yet is marked for staff review. It shows as covered only after the ISSN appears in the catalogue.

A registry sometimes attaches another publisher's journal list to an agreement. The browser checks for overlap between publishers and holds such a list back. It keeps the link to the registry, and library staff can load the correct titles from the signed contract.

## Participation and caps

Each institution sees only the agreements it takes part in, even when several universities share the same agreement record. An institution can attach its own journal list to a shared deal without changing what other institutions see.

The yearly article caps and the conditions, such as who must be the corresponding author or which article types qualify, come from the deal pages on openaccess.nl. The browser links contract PDFs for reading but doesn't extract terms from them. When the cap wording is unclear or a section is missing, the deal is marked for staff review.

When a deal reaches its yearly cap, search results and the journal finder show that the cap is reached. Authors can then see that the institution may no longer pay for publishing in that journal.

Some deals pay the full fee in hybrid journals but give only a discount in the publisher's fully open access journals, as the SAGE deal does. The journal finder shows "Discounted APC" for those fully open access journals and leaves them out when you choose a budget of €0.

## Publishers, imprints, and mismatches

Journals often move between publishers or appear under an imprint, such as LWW, which belongs to Wolters Kluwer. The browser uses the OpenAlex publisher hierarchy to group imprints under their parent publisher.

A deal appears on the page of the parent publisher that owns most of its journals. When OpenAlex names a different current publisher for a journal on an active deal, the browser lists the journal as a mismatch. Library staff can then check whether the journal changed publisher after the contract started.

## Read agreements

The **Read** tab on the deals page lists the library's read agreements. These are subscriptions and the reading part of read-and-publish contracts. A read agreement only gives researchers access to read. Read agreements never appear in journal search, on journal or publisher pages, or in the counts of publishing deals. Only the cited literature page uses them.

Each read agreement names its source:

- A budget list agreement comes from the library's budget list.
- An EZproxy agreement comes from the list of platforms that the library makes available through its EZproxy server. It shows that the library gives access to the platform, but not which titles it subscribes to.
- A manual agreement records a contract that the library supplied.

A read agreement covers a cited work through rules. A rule names a journal's ISSN-L, a single OpenAlex source such as a conference or book series, or a publisher in the OpenAlex hierarchy, limited to certain source types and publication years. A read-and-publish agreement also covers the journals of its publishing deal.

Library staff enter these agreements by hand, so each rule refers to a named source. When the library supplies its holdings in KBART format, title lists can replace the rules that cover whole platforms.

## Contract text

Several deals have their contract as a PDF on openaccess.nl. The browser converts these PDFs to text so that you can read and search them without downloading the file. When a converted text exists, the deal card and the deal panel on a journal page show a **Contract text** link. The text page shows the contract with its formatting, a link to the original PDF, and the date of conversion. The search box on the deals page also searches the contract texts.

Library staff start the PDF-to-text conversion by hand. Each run downloads every contract PDF and converts only the new and changed ones, so a renewed contract gets a new text. Scanned contracts without a text layer go through optical character recognition (OCR). A newly published contract appears after the next run.

## The public export

The register is also served as open data, outside any institution: `GET /api/v1/deals/export` returns JSON, and `GET /api/v1/deals/export.csv` returns the same rows as a CSV file called deals-nl.csv. Both answer for every deal in the register, defaulting to the current agreements; the `status` query parameter selects `archive` or `all`.

Each row carries the deal's ESAC ID, publisher, consortium, period, duration text, corresponding-author rule, summary, cap wording and numbers, contract, openaccess.nl, and JCT links, the curation flags, the names of every participating institution, and the number of journals on the shared sheet list. The CSV spells the institution names with ` | ` so the column stays one cell. The export changes when the register changes; it is not a frozen snapshot.

## Corrections and limits

Library administrators can edit a deal's period, status, caps, summary, participating institutions, and covered journals. These edits, removed titles, and exclusions for one institution stay in place when the browser refreshes the sources.

Keep these limits in mind:

- Deal lists update on a schedule and after staff review, so a recent renewal or a title added in the middle of the year can appear later than the publisher's announcement.
- Agreements that a single institution signed often have no public journal list until library staff add one.
- A new journal without a registered ISSN-L can show as uncovered until the ISSN catalogue includes it.
