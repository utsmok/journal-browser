# How data is processed

Open Journal Browser builds its views from explicit matching and filtering rules, with precision preferred over broad guessing. Exact persistent identifiers such as DOIs, ORCIDs, linking ISSNs, and ROR identifiers confirm links automatically, while uncertain matches wait for manual review.

## Core rules

1. **Exact identifiers come first**: Automatic matching relies on verified persistent identifiers so false merges do not distort publication or open access counts.
2. **Each count represents one clear population**: When the university's Pure repository and OpenAlex disagree on publication counts, the Pure count appears as the primary figure and the OpenAlex count appears separately as a cross-check.
3. **Raw records stay intact**: Filtering happens when building lists and counts while source records remain intact, so rules can be refined without losing original data.
4. **Curator edits survive refreshes**: Manual identity reviews, hidden ISSNs, and deal adjustments remain intact across data harvests.

## Institutional publications and exclusions

The university's Pure repository provides the canonical publication roster, person records, and organisational structure within the institution's configured publication-year window.

An author appears in default author search results only when their Pure person record or work-level affiliation traces up the organisational tree to the university's root ROR identifier. Direct links to unconfirmed author profiles stay reachable, and an exact name query can surface an unverified profile with a notice.

Because the browser measures scholarly journal publishing and open access uptake, 17 non-journal work types are excluded from every count, list, chart, and export. Excluded types are `preprint`, `posted-content`, `working-paper`, `book`, `monograph`, `dataset`, `software`, `other`, `erratum`, `supplementary-materials`, `peer-review`, `paratext`, `reference-entry`, `book-review`, `retraction`, `libguides`, and `standard`.

Book chapters and book parts stay included because conference proceedings frequently use those types in Pure, Crossref, and OpenAlex.

Publications link to a journal first through OpenAlex by DOI, then through Crossref for remaining DOIs, and finally through Pure's own ISSN records. Many institutional records such as dissertations, reports, and book chapters have no ISSN anywhere, so institutional publication totals use pre-computed aggregate counts.

## Matching researchers and works not in Pure

Author matching runs only within shared DOI-matched publications. For each shared publication, the pipeline checks external authorships in strict order:

1. **Exact ORCID match**: Matches the Pure person's ORCID against the external authorship. Co-authorship-inferred ORCID placeholders from OpenAIRE are ignored.
2. **Exact full name**: Matches when the normalized full name hits one unique external author on the publication.
3. **Canonical initials and family name**: Matches abbreviated Pure names against full given names on external records.
4. **Unique family name**: Matches when only one co-author on the publication carries that surname.
5. **Strict fuzzy name**: Matches when the family name is identical and initials plus family name meet a strict similarity floor.

Three safeguards prevent false merges. First, the unique-surname and fuzzy steps are disabled for East Asian names with common surnames. Second, multiple OpenAlex author identifiers merge automatically for one person only when they never co-occur on the same work and their ORCID records agree. Third, fuzzy or conflicting matches wait for administrator review, and confirmed or rejected decisions are never overwritten.

An author page shows two separate lists. The canonical list displays active Pure works inside the publication-year window, enriched by DOI with OpenAlex citations, FWCI, retraction flags, and open access status, plus OpenAIRE project and license details. A second list shows works attributed to the author's confirmed OpenAlex profiles whose DOIs do not appear in Pure.

To avoid false gap entries, the missing-works list excludes the 17 non-journal types and drops items whose primary OpenAlex location is a repository such as Zenodo or the university's own Pure portal. Multi-chapter books are grouped under their parent volume and tagged when that volume or a matching title already exists in Pure.

Author research topics are weighted proportionally by each journal's per-topic work counts at the subfield level so large multidisciplinary journals do not assign generic topics to unrelated researchers.

## Work-level open access status

For individual publications, OpenAlex supplies the primary open access status. When duplicate OpenAlex records share a DOI with conflicting statuses, the most open status applies in order from diamond and gold to hybrid, green, bronze, and closed.

Pure's own repository access rights fill in only when OpenAlex has no match, mapping publicly readable full text to green and restricted or embargoed items to closed. OpenAIRE's open access label stays visible separately on detail views for comparison.

## Journal catalogue and search ranking

OpenAlex supplies the global catalogue of publishing sources, consolidated by canonical linking ISSN (ISSN-L). A journal appears in default search and facets when it has more than three global works in the institution's data window. Other venue types such as book series appear when the institution has at least one canonical work in them.

Venues whose titles contain `conference`, `proceedings`, `symposium`, `workshop`, `abstracts`, or `meetings` stay hidden from default search unless they are covered by an active institutional deal or contain at least one institutional work. Administrators can also hide specific ISSNs from search, facets, similar-journal lists, and author venues.

Keyword search combines full-text relevance with global prominence and the institution's own publication count so locally used journals win ties over obscure titles with the same name. When an exact or full-text search returns zero results, fuzzy trigram matching runs automatically.

## Journal scope tags

A tagging job runs the GLiClass zero-shot classifier (knowledgator/gliclass-modern-base-v3.0, Apache-2.0) over each journal's title, OpenAlex topics and DOAJ subjects, and stores the subject labels that clear their threshold in `journal_scope_tags` with the model revision and tagging date. Ten labels ship: archaeology, economics journal, education research, engineering journal, environmental science, humanities journal, mathematics journal, medical journal, public health, and social sciences journal.

The labels appear as a "Journal scope" facet group in search once the job has run; each chip narrows search to journals the model tagged with that label. The tags are model output that a pilot spot-checked against DOAJ records (see the report in the repository's `docs/dev/` notes), not editorial data: journals are never removed from search for lacking a tag, and a journal without a DOAJ record can still carry tags derived from its title and topics. The job runs on a host with the optional `scope-tags` dependency group installed; it is not part of the scheduled waves.

## Semantic search, similar journals, and the journal finder

Journal similarity uses a 384-dimension vector built from each journal's cleaned title (with common boilerplate words removed), its top five OpenAlex topics, and the titles of its three most cited works. Author journal suggestions average the vectors of the author's distinct journals weighted by publication count.

Search queries and journal finder abstracts run locally in memory and are never stored, logged, or sent to any external AI provider.

The journal finder ranks semantic candidates deterministically from cosine similarity plus fixed bonuses for diamond open access, active institutional deals (with a smaller bonus when capped), gold open access within budget, structured funder compliance, institutional publishing history, and Scimago Q1 or Q2 quartiles. When strict budget or funder filters leave fewer than three matches, relaxed alternatives appear separately with the relaxed rule noted on each card.

## Why a result ranks

Semantic search results and similar-journal lists carry a one-line explanation under each row, using the same wording as the journal finder: the topic-match percentage from the embedding distance, query words that also appear in the journal's title or primary topic, and the strongest access signal on the row (an active institutional deal, diamond or gold open access, a green route, or the Scimago quartile). Nothing about the ranking is computed by an external service; the line is assembled from the same fields the row already shows. Keyword-search rows keep the relevance score implicit, so they carry no line.

## The journal neighbourhood map

Journal pages can include a small network map of the journal and its nearest neighbours. One signal reuses the similarity vectors: the closest journals by cosine distance. The other is co-citation: which journals UT citing works reference together with this journal, computed from the same cited-reference data as the cited-works dashboard and measured per citing work. A journal appears on the map by topic similarity, by co-citation, or both; journals with neither signal get no map. Positions come from a two-dimension projection of the similarity vectors, circle size follows the institution's publication count, edge thickness follows the signal strength, and the colour groups journals by their primary OpenAlex subfield. Clicking a circle opens that journal.

## Bibliodiversity indicators

The institution home page and each journal page show bibliodiversity indicators, framed after Ithaka S+R's "Assessing collections for bibliodiversity" (November 2026). There is no single bibliodiversity score; every indicator is a plain share, and the share of output an indicator could not resolve stays visible instead of being dropped. All indicators are computed from stored columns at request time, so they follow the data on every refresh without a separate harvest step.

Per journal, the header line shows the publication language (the modal article language in OpenAlex, or the journal's first DOAJ manuscript language when no article language was observed), the publisher country (the ROR record of the canonical publisher, or else the journal's own OpenAlex country), the publisher type, and two diversity indexes over the journal's OpenAlex topic shares labeled by subfield: Shannon entropy, where exp(Shannon) is the effective number of equally sized subfields, and the Gini-Simpson index, the probability that two of the journal's works fall in different subfields. The publisher type maps the publisher's ROR organisation types: education becomes a university press, company becomes a commercial publisher, and nonprofit, facility, or other become a society or nonprofit publisher. When a record lists several types, what the organisation is outranks how it trades, so an education record wins over a company record. Types the categories do not cover, such as healthcare or government, stay unknown.

The institution card ("Publishing portfolio") works over the institution's OpenAlex works of the last five complete years; the endpoint accepts a different window length in years as a query parameter. A work counts towards a journal when OpenAlex resolves its venue to a journal in the store. The card shows the share of output in diamond venues (venues with no author-side charges, from the fused DOAJ and OpenAlex venue model or OpenAIRE's diamond flag), the share in non-English venues, and the share in small-publisher venues. A publisher is small when fewer than 50 journals in the site's journal store share its canonical name, which separates the large commercial presses from the long tail of society, university, and regional publishers. The card also breaks the output down by publisher type and publisher country (top entries plus other, with an unknown bucket), and reports Shannon and Simpson diversity over the OpenAlex subfields of the window's works, where each work spreads across its journal's topics in proportion to that journal's own topic counts.

A QSS 2025 study of OpenAlex coverage (10.1162/qss.a.1) found that language and publisher-country metadata are thin outside gold and diamond journals, so the unknown shares ride along with every indicator; the journal page states the source of each value in its explanation tooltip.
