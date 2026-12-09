# Cited literature

The cited literature page shows which publishers, journals, and works the university's researchers cite, along with the open access split of the cited works. Library staff use these figures to see where reading demand sits and which reading agreements matter most.

## Where the data comes from

| Source | What it provides |
|---|---|
| Pure | The citing works: institutional publication records with publication year, work type, and active status |
| OpenAlex (citing matches) | Confirmed OpenAlex work identifiers and reference lists for the university's citing works |
| OpenAlex (cited works) | Metadata for each cited work, including title, work type, year, language, journal, topics, open access status, and publisher lineage |
| Publishing deal register | Current institutional agreements from openaccess.nl, JCT/ESAC, OA Forward, and local curation, matched to cited journals |
| Read access register | The library's read agreements and subscriptions, curated from the library budget list and the EZproxy platform list, matched to cited journals, sources, and publishers |

## What a citation means here

A citation is one entry in the reference list of a work published by the university's researchers. A reference serves as an indirect proxy for reading demand; researchers read works they never cite, and they can cite works read through preprint servers, colleagues, or print collections.

## How citations are matched and grouped

1. Active Pure works inside the citing window enter the set when they have a confirmed OpenAlex work match. Pure records whose DOIs match no OpenAlex work stay outside the set, and the page reports the matched share as coverage.
2. If a single Pure work corresponds to more than one OpenAlex record, their reference lists are merged and deduplicated so duplicate records never double-count a citation.
3. Each distinct cited work carries its journal, top-level publisher lineage, and current open access status.
4. Cited works link to any current institutional deal covering their journal. When more than one active deal covers the same journal, the agreement with the latest end year applies.
5. Cited works separately link to the read agreement that gives access to them. A read agreement can cover a list of journals, single sources such as a conference or book series, or everything a publisher hosts of certain source types, optionally limited to publication years. A read-and-publish agreement also covers the journal list of its publishing deal. When several read agreements match, a journal or source rule wins over a publisher rule.

## Terms on the cited literature page

- **Needs access**: A cited reference counts as needing access when the cited work's open access status falls inside the selected need level, set to `closed` by default. You can widen this filter to include `bronze` (free on the publisher website today without an open license) and `green` (available in a repository).
- **Read access**: A cited work that a current read agreement covers. Researchers can read it through the library even when it is closed. The read filter selects works with or without read access.
- **Publishing deal**: A cited work in a journal that a current publishing deal covers. The publishing deal filter selects these works. A publishing deal says where researchers can publish open access, not what they can read.
- **Uncovered gap**: A reference that needs access and has no read access. The Overview splits the gap by content kind, so that journal content a read agreement could cover stands apart from books and from references that no publisher can be named for.
- **Content kind**: Every reference belongs to one kind. Journals and proceedings are articles, reviews and conference papers with a known publisher. Books are books, chapters and reference entries, and everything on an e-book platform; the read register has no e-book rules yet, so the Gaps view shows books in their own section. Not attributable covers references with an unknown publisher or with a repository as their only source.
- **Default citing window**: The Overview, Gaps and Agreements views show the last three complete citing years, because current agreements are judged on current reading. The Units and Explore views show every harvested citing year. The year control at the top of the page overrides both. The harvest's last complete year is served with the summary (`complete_max`, set by `JB_CITED_COMPLETE_THROUGH_YEAR`); the window ends there unless the year control's checkbox includes the current, still incomplete year, which every request on the page then counts through the `partial` parameter.
- **Organisational units**: A citing work belongs to the research groups, faculties and institutes recorded on the work in Pure at publication time. When the work records no unit at a level, the current Pure profiles of its university authors decide. The unit filter, the faculty counts and the Units view all use this rule.
- **Agreements**: The view lists every current read agreement with the references that need access it serves, so that agreements with little use stand out next to the gaps.
- **Unit profile**: The Units view describes one faculty, research group or institute per citing year: its citing works, references per work, the share needing access, read coverage, citation age, and how much its mix of cited journals changes from one year to the next.
- **Counting unit**: The switch below the headline numbers sets what every number on the page counts. References count every citation, so a cited work that five university works cite counts five times. Cited works count each referenced work once.
- **Age of a reference**: Calculated as the citing work's publication year minus the cited work's publication year. Negative values stay visible because preprints and ahead-of-print items can carry an earlier citing year than cited year. Age stays blank if either year is missing.
- **Own work**: Marks references to the institution's own confirmed publications. Use the own-work filter to separate self-citations from external reading demand.
- **Unknown publisher**: Applied when metadata for a cited work is missing, OpenAlex lists no publishing source, or the source lists no host organisation.
- **No publisher**: Applied when a cited work's primary source is a repository (such as arXiv, PubMed, SSRN, or Zenodo) or when its OpenAlex lineage ends at a university rather than a publisher. Many of these records are journal articles whose journal OpenAlex did not resolve, so part of them is closed. They remain in all totals and share one grouped row whose imprint level lists the repositories.
- **Unknown status**: Applied when a cited work has not been fetched yet or has no record in OpenAlex. Unknown-status and unknown-publisher rows stay in totals so shares sum to 100%.
- **Clean filter**: By default, the page excludes cited items flagged by OpenAlex as retracted or as paratext (such as abstracts and errata). A filter toggle includes them when needed.
- **Deal scenario**: The panel on the Gaps view estimates what a new read agreement would cover. Pick publishers, and the panel shows the share of uncovered journal and proceedings references that an agreement with them would cover. Books and references without a nameable publisher are left out, and the panel states how many.
- **Citing works**: The tab lists the university's own works with their reference counts and the journal each work appeared in, reports per year how many Pure works have a DOI, an OpenAlex match, and a reference list, and sums up the citing works per journal with the number of works, their references and the share a read agreement covers. From this tab you can download every reference as a spreadsheet or as CSV, optionally for a pasted list of DOIs. The spreadsheet has five sheets. References holds one row per reference, with the journal title and ISSN-L of the citing work and of the cited work. Per DOI holds one row per citing work with its cited journals in one cell, separated by ` ¦ `. Citing journals holds one row per journal of the citing works. Coverage holds the yearly coverage counts, and about holds notes on the download. A spreadsheet for a DOI list has a sixth sheet, unmatched, with the DOIs that produced no rows. One download holds at most 750,000 references, about four citing years for the whole university. A larger selection is refused, so narrow the citing years or the units. A conference paper or book chapter has no journal. It carries the name of its OpenAlex source, such as the proceedings or the book series, and an empty ISSN-L.
- **Co-citation**: Two journals are co-cited when one university work cites both. Pick a focus journal, and the tab ranks the journals most often co-cited with it within the current filters, for example within one faculty. The cosine score divides the number of shared citing works by the square root of the product of both journals' citing works, so large journals do not dominate. Next to this list the tab shows the journals the browser finds similar by text embeddings, so you can compare both methods.
- **Relative share**: With a faculty or group selected, the Journals tab and the Units view compare each journal's share within the selection to its share across the whole university. A value above 1 means the selection cites the journal more than the university does on average. Journals with fewer than 20 references in the selection get no value, because a few citations would give extreme ratios.
- **Open access**: The Open access view shows per year how much of the cited literature is open now, split into gold, diamond, hybrid, bronze and green, and how much reading depends on a read agreement (needs access with read access against needs access without). The rows table repeats the two shares per faculty, institute, research group, publisher or read agreement, and a row-year with fewer than 30 known references stays empty. Because the open access status is today's status, a trend by citing year shows how much of what researchers cited in a year is open now.

## What the data does not cover

- **Unindexed cited works**: Works absent from OpenAlex remain unknown because reference lists contain bare identifiers without descriptive metadata.
- **Incomplete reference lists**: OpenAlex reference lists are incomplete, particularly for conference papers and older works. Coverage figures count only citing works with at least one stored reference.
- **Uncited reading**: Heavily used textbooks, reference works, or datasets that researchers read without citing show no demand here.
- **Point-in-time open access status**: Open access status reflects when the cited work was fetched, matching current reading access needs.
- **Read access outside the register**: Read access reflects the curated read agreements only. Until the library's holdings (KBART) are loaded, agreements taken from the EZproxy platform list are assumed to cover what the platform hosts, and title-level exceptions or backfile limits can be missing.
- **Reference lists compared with Crossref**: On a sample of university articles from 2024 with open Crossref references, OpenAlex held about 94% of the references Crossref lists. Works without any reference list in OpenAlex had none in Crossref either.
