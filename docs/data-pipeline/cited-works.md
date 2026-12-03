# Cited literature

The cited literature page shows which publishers, journals, and works the university's researchers cite, along with the open access split of the cited works. Library staff use these figures to see where reading demand sits and which reading agreements matter most.

## Where the data comes from

| Source | What it provides |
|---|---|
| Pure | The citing works: institutional publication records with publication year, work type, and active status |
| OpenAlex (citing matches) | Confirmed OpenAlex work identifiers and reference lists for the university's citing works |
| OpenAlex (cited works) | Metadata for each cited work, including title, work type, year, language, journal, topics, open access status, and publisher lineage |
| Publishing deal register | Current institutional agreements from openaccess.nl, JCT/ESAC, OA Forward, and local curation, matched to cited journals |

## What a citation means here

A citation is one entry in the reference list of a work published by the university's researchers. A reference serves as an indirect proxy for reading demand; researchers read works they never cite, and they can cite works read through preprint servers, colleagues, or print collections.

## How citations are matched and grouped

1. Active Pure works inside the citing window enter the set when they have a confirmed OpenAlex work match. Pure records whose DOIs match no OpenAlex work stay outside the set, and the page reports the matched share as coverage.
2. If a single Pure work corresponds to more than one OpenAlex record, their reference lists are merged and deduplicated so duplicate records never double-count a citation.
3. Each distinct cited work carries its journal, top-level publisher lineage, and current open access status.
4. Cited works link to any current institutional deal covering their journal. When more than one active deal covers the same journal, the agreement with the latest end year applies.

## Terms on the cited literature page

- **Needs access**: A cited reference counts as needing access when the cited work's open access status falls inside the selected need level, set to `closed` by default. You can widen this filter to include `bronze` (free on the publisher website today without an open license) and `green` (available in a repository). A closed work in a journal covered by a current institutional deal counts as covered.
- **Uncovered gap**: A reference that needs access and whose journal no current institutional deal covers. The headline numbers show this gap and its share of the total, and the Publishers and Journals tabs sort by it by default so that the largest reading gap comes first.
- **Counting unit**: The switch below the headline numbers sets what every number on the page counts. References count every citation, so a cited work that five university works cite counts five times. Cited works count each referenced work once.
- **Age of a reference**: Calculated as the citing work's publication year minus the cited work's publication year. Negative values stay visible because preprints and ahead-of-print items can carry an earlier citing year than cited year. Age stays blank if either year is missing.
- **Own work**: Marks references to the institution's own confirmed publications. Use the own-work filter to separate self-citations from external reading demand.
- **Unknown publisher**: Applied when metadata for a cited work is missing, OpenAlex lists no publishing source, or the source lists no host organisation.
- **No publisher**: Applied when a cited work's primary source is a repository (such as arXiv, PubMed, SSRN, or Zenodo) or when its OpenAlex lineage ends at a university rather than a publisher. These works remain in all totals and share one grouped row whose imprint level lists the repositories and whose open access split shows how much is free to read.
- **Unknown status**: Applied when a cited work has not been fetched yet or has no record in OpenAlex. Unknown-status and unknown-publisher rows stay in totals so shares sum to 100%.
- **Clean filter**: By default, the page excludes cited items flagged by OpenAlex as retracted or as paratext (such as abstracts and errata). A filter toggle includes them when needed.
- **Deal scenario**: The tab estimates what a new deal would gain. Pick publishers, and the tab shows the share of references that need access a deal with those publishers would cover, before and after the deals the institution already has.

## What the data does not cover

- **Unindexed cited works**: Works absent from OpenAlex remain unknown because reference lists contain bare identifiers without descriptive metadata.
- **Incomplete reference lists**: OpenAlex reference lists are incomplete, particularly for conference papers and older works. Coverage figures count only citing works with at least one stored reference.
- **Uncited reading**: Heavily used textbooks, reference works, or datasets that researchers read without citing show no demand here.
- **Point-in-time open access status**: Open access status reflects when the cited work was fetched, matching current reading access needs.
- **Subscriptions outside the register**: Deal coverage reflects only agreements in the browser's publishing deal register. Separate library subscriptions outside that register do not mark a cited journal as covered.
