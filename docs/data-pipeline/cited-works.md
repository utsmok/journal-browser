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
- **Uncovered gap**: A reference that needs access and has no read access. The headline numbers show this gap and its share of the total, and the Publishers and Journals tabs sort by it by default so that the largest reading gap comes first.
- **Counting unit**: The switch below the headline numbers sets what every number on the page counts. References count every citation, so a cited work that five university works cite counts five times. Cited works count each referenced work once.
- **Age of a reference**: Calculated as the citing work's publication year minus the cited work's publication year. Negative values stay visible because preprints and ahead-of-print items can carry an earlier citing year than cited year. Age stays blank if either year is missing.
- **Own work**: Marks references to the institution's own confirmed publications. Use the own-work filter to separate self-citations from external reading demand.
- **Unknown publisher**: Applied when metadata for a cited work is missing, OpenAlex lists no publishing source, or the source lists no host organisation.
- **No publisher**: Applied when a cited work's primary source is a repository (such as arXiv, PubMed, SSRN, or Zenodo) or when its OpenAlex lineage ends at a university rather than a publisher. These works remain in all totals and share one grouped row whose imprint level lists the repositories and whose open access split shows how much is free to read.
- **Unknown status**: Applied when a cited work has not been fetched yet or has no record in OpenAlex. Unknown-status and unknown-publisher rows stay in totals so shares sum to 100%.
- **Clean filter**: By default, the page excludes cited items flagged by OpenAlex as retracted or as paratext (such as abstracts and errata). A filter toggle includes them when needed.
- **Deal scenario**: The tab estimates what a new agreement would gain. Pick publishers, and the tab shows the share of references that need access a new agreement with those publishers would cover, before and after the read access the institution already has.
- **Citing works**: The tab lists the university's own works with their reference counts, and reports per year how many Pure works have a DOI, an OpenAlex match, and a reference list. From this tab you can download every reference as a spreadsheet, optionally for a pasted list of DOIs. One sheet holds one row per reference; another holds one row per citing work with its cited journals in one cell, separated by ` ¦ `.
- **Co-citation**: Two journals are co-cited when one university work cites both. Pick a focus journal, and the tab ranks the journals most often co-cited with it within the current filters, for example within one faculty. The cosine score divides the number of shared citing works by the square root of the product of both journals' citing works, so large journals do not dominate. Next to this list the tab shows the journals the browser finds similar by text embeddings, so you can compare both methods.
- **Relative share**: With a faculty or group selected, the Journals tab compares each journal's share within the selection to its share across the whole university. A value above 1 means the selection cites the journal more than the university does on average.

## What the data does not cover

- **Unindexed cited works**: Works absent from OpenAlex remain unknown because reference lists contain bare identifiers without descriptive metadata.
- **Incomplete reference lists**: OpenAlex reference lists are incomplete, particularly for conference papers and older works. Coverage figures count only citing works with at least one stored reference.
- **Uncited reading**: Heavily used textbooks, reference works, or datasets that researchers read without citing show no demand here.
- **Point-in-time open access status**: Open access status reflects when the cited work was fetched, matching current reading access needs.
- **Read access outside the register**: Read access reflects the curated read agreements only. Until the library's holdings (KBART) are loaded, agreements taken from the EZproxy platform list are assumed to cover what the platform hosts, and title-level exceptions or backfile limits can be missing.
- **Reference lists compared with Crossref**: On a sample of university articles from 2024 with open Crossref references, OpenAlex held about 94% of the references Crossref lists. Works without any reference list in OpenAlex had none in Crossref either.
