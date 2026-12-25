# How data is processed

The browser links records from different sources only when they share an exact identifier: a DOI, an ORCID, a linking ISSN, or a ROR ID. A match that rests on names or titles waits for a person to confirm it.

## Rules that apply everywhere

1. Automatic links use exact identifiers only, so that two different works or people are never counted as one.
2. Each number counts one population. When Pure and OpenAlex give different publication counts, the browser shows the Pure count and lists the OpenAlex count beside it as a check.
3. The browser keeps every record as the source delivered it and filters only when it builds a list or a count. A changed rule therefore never needs a new download.
4. Corrections made by hand stay in place after every refresh. These include confirmed or rejected author matches, hidden ISSNs, and changes to deals.

## Institutional publications and exclusions

Pure supplies the institution's publications, researchers, and organisational units for the publication years the institution has configured.

An author appears in the default author search only when their Pure record, or the affiliation on one of their works, leads up the organisational tree to the university. A direct link to an unconfirmed author profile still works, and a search for the exact name shows such a profile with a notice.

The browser measures journal publishing and open access, so it leaves 17 work types out of every count, list, chart, and export: `preprint`, `posted-content`, `working-paper`, `book`, `monograph`, `dataset`, `software`, `other`, `erratum`, `supplementary-materials`, `peer-review`, `paratext`, `reference-entry`, `book-review`, `retraction`, `libguides`, and `standard`.

Book chapters and book parts stay in, because Pure, Crossref, and OpenAlex often record conference papers with those types.

A publication is linked to its journal through OpenAlex by DOI first, then through Crossref for the DOIs OpenAlex doesn't know, and last through the ISSN in the Pure record. Many dissertations, reports, and book chapters have no ISSN in any source. Institutional totals therefore come from counts computed for the whole institution, not from adding up journals.

## Matching researchers and works not in Pure

Author matching only compares the authors of publications that Pure and the external source share by DOI. For each shared publication, the browser tries these rules in order and stops at the first match:

1. The Pure person's ORCID equals the ORCID on the external authorship. OpenAIRE sometimes guesses an ORCID from co-authorship, and those guesses are ignored.
2. The full name matches exactly one external author on the publication.
3. The initials and family name in Pure match the full given names on the external record.
4. Only one co-author on the publication has that family name.
5. The family name is identical, and the initials and family name together reach a strict similarity threshold.

Three safeguards prevent false matches:

- Rules 4 and 5 are switched off for East Asian names with common family names.
- Two OpenAlex author IDs merge into one person only when they never appear on the same work and their ORCID records agree.
- A fuzzy or conflicting match waits for an administrator. The browser never overwrites a confirmed or rejected decision.

An author page shows two lists. The first holds the author's current Pure works inside the publication-year window, with citations, FWCI, retraction flags, and open access status from OpenAlex, and project and licence details from OpenAIRE. The second holds works on the author's confirmed OpenAlex profiles whose DOIs are not in Pure.

The second list leaves out the 17 excluded work types and any work that OpenAlex mainly locates in a repository, such as Zenodo or the university's own Pure portal. Chapters of one book are grouped under the book and marked when the book, or a work with the same title, is already in Pure.

An author's research topics are weighted by how many works each of their journals has per subfield, so that a large multidisciplinary journal doesn't give every author who publishes there the same broad topics.

## Open access status of a publication

OpenAlex supplies the open access status of each publication. When two OpenAlex records share a DOI and disagree, the most open status wins, in this order: diamond, gold, hybrid, bronze, green, closed.

Pure's access rights are used only when OpenAlex has no record. Public full text in Pure counts as green, and restricted or embargoed full text counts as closed. Detail pages also show OpenAIRE's open access label for comparison.

## Journal catalogue and search ranking

OpenAlex supplies the catalogue of journals and other venues, merged by linking ISSN (ISSN-L). A journal appears in default search and in the filter counts when it has more than three works worldwide in the institution's data window. Other venue types, such as book series, appear when the institution has at least one work in them.

Venues whose titles contain `conference`, `proceedings`, `symposium`, `workshop`, `abstracts`, or `meetings` are hidden from default search, unless an active deal covers them or the institution has published in them. Administrators can hide further ISSNs from search, filters, similar-journal lists, and author pages.

Keyword search ranks titles that start with your query first. Within that group, and among the other matches, it ranks by text relevance, then gives a small boost for the journal's total number of works and the institution's number of works in it. Of two journals with the same name, the one the institution publishes in therefore comes first. When a search finds nothing, the browser repeats it with fuzzy matching that tolerates typos.

## Journal subject tags

The browser tags journals with subjects using an automated zero-shot classifier. It reads each journal's title, OpenAlex topics, and DOAJ subjects. A journal gets a tag when the classifier's confidence reaches the subject's threshold: 0.5 for medical journal and social sciences journal; 0.9 for archaeology, economics journal, education research, and humanities journal; 0.95 for engineering journal and environmental science; and 0.97 for mathematics journal and public health. A spot check of 585 tags across all score levels found that lower scores gave too many wrong subjects for the stricter labels.

In search, the tags form the **Journal scope** filter. Choosing a subject narrows the results to the journals tagged with it. The tags are a model's guess, not editorial data. A pilot compared them with DOAJ subjects before they shipped, and a journal without a tag is never removed from search. A journal without a DOAJ record can still get tags from its title and topics. The tagging runs separately from the scheduled harvests, and each run replaces all tags.

## Semantic search, similar journals, and the journal finder

Journal similarity compares 384-dimension vectors. Each vector encodes the journal's title (without common words such as "journal" and "international"), its top five OpenAlex topics, and the titles of its three most cited works. Journal suggestions for an author average the vectors of the author's journals, weighted by how often the author published in each.

The browser encodes your search query or abstract on its own server. It doesn't store or log the text, and it doesn't send it to an outside AI service.

The journal finder ranks its candidates by vector similarity plus fixed bonuses. It also looks at the 30 journals closest to your text and notes which OpenAlex topics they share. Journals that publish on those topics rank higher, so a journal from another field with similar wording drops down. This topic check counts most in the diamond section. Bonuses go to an active deal (a smaller bonus when the deal has a cap), gold open access within your budget, a funder policy the journal meets, and earlier publications by the institution. The same input always gives the same ranking. When a strict budget or funder filter leaves fewer than three journals, the finder also lists close alternatives and names the rule it relaxed for each.

Up to three diamond journals appear in their own section, **Diamond alternatives**, above the other matches. The section leaves out journals that don't accept English, based on the languages the journal declares to DOAJ or otherwise on the language of most of its works. Journals that DOAJ doesn't list and journals with fewer than 100 works since 2020 rank lower.

## Why a result ranks where it does

Semantic search results and similar-journal lists show one line under each row that explains the match, in the same words as the journal finder. The line can contain the topic match as a percentage, the words of your query that also appear in the journal's title or main topic, and the strongest access fact for the row: an active deal, diamond or gold open access, or a green route. The browser builds the line from the fields the row already shows. Keyword search results have no such line.

## The journal neighbourhood map

A journal page can show a small map of the journal and its nearest neighbours. A journal joins the map for one of two reasons, or both:

- Its vector is among the closest to this journal's vector.
- Works by the institution's researchers often cite it together with this journal. This count comes from the same reference data as the cited literature page and is counted per citing work.

A journal with neither kind of neighbour has no map. The positions come from a two-dimensional projection of the vectors. Circle size shows the institution's number of works in the journal, line thickness shows how strong the link is, and colour groups journals by their main OpenAlex subfield. Select a circle to open that journal.

## Bibliodiversity indicators

The publisher directory and each journal page show bibliodiversity indicators, based on Ithaka S+R's report "Assessing collections for bibliodiversity" (November 2026). The browser doesn't combine them into one score. Each indicator is a plain share, and the share the browser couldn't determine is shown, not dropped. The indicators are computed from stored data each time a page loads, so they follow every refresh.

On a journal page, the header shows the publication language, the publisher's country, the publisher type, and two diversity indexes over the journal's subfields:

- The language is the most common article language in OpenAlex. When OpenAlex has none, the first manuscript language in DOAJ is used.
- The country comes from the publisher's ROR record, or else from the journal's OpenAlex record.
- The publisher type comes from Jisc Open Policy Finder first: the first publisher of the journal whose role is commercial, society, university, independent journal, or governmental decides it. Jisc records cover most journals. Otherwise, for journals without a publisher record (mostly book series and conference proceedings), the harvest job resolves the journal's host organisation from OpenAlex to its ROR record and asks Wikidata what kind of organisation it is: when Wikidata says the host is a learned society or professional association, that answer wins over ROR (because ROR lists IEEE under education), while a Wikidata answer of "publisher" never overrides ROR so university presses keep their label. For remaining journals with a curated publisher row, the publisher's ROR types apply (education becomes a university press, company becomes a commercial publisher, and nonprofit, facility, or other become a society or nonprofit publisher, with organisation role beating business model). Journals in none of these sources show as unknown.
- The two indexes summarise how the journal's works spread over OpenAlex subfields. exp(Shannon) is the number of equally large subfields that would give the same spread. The Gini-Simpson index is the chance that two of the journal's works fall in different subfields.

The **Publishing portfolio** card at the top of the unfiltered publisher directory covers the institution's Pure works from the last five complete years: the works that aren't retired and aren't of an excluded type such as a preprint or book. A work counts when Pure matching links it to a journal in the catalogue with a known publisher. The card shows three shares:

- Output in diamond journals, which charge authors nothing, according to DOAJ and OpenAlex or OpenAIRE's diamond flag.
- Output in journals that don't publish in English.
- Output with small publishers, meaning publishers with fewer than 50 journals in the catalogue.

The card also splits the output by publisher type and publisher country, with the largest entries, an "other" group, and an "unknown" group. It ends with the Shannon and Simpson indexes over the subfields of the works. Each work counts towards its journal's subfields in proportion to that journal's own topic counts.

A 2025 study of OpenAlex coverage in Quantitative Science Studies ([10.1162/qss.a.1](https://doi.org/10.1162/qss.a.1)) found that language and publisher country are often missing outside gold and diamond journals. For that reason every indicator shows its unknown share, and each tooltip on the journal page names the source of the value.
