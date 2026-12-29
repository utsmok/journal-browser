# Cited literature

The cited literature page shows which publishers, journals, and works the university's researchers cite, and how much of that is open access. Library staff use it to see what researchers read and which read agreements serve them.

## Where the data comes from

| Source | What the browser takes from it |
|---|---|
| Pure | The citing works: the university's publications, with publication year, work type, and status |
| OpenAlex, for citing works | The confirmed OpenAlex record of each citing work and its reference list |
| Europe PMC, for citing works | The reference list in the full text of a citing work, read when OpenAlex holds no references for it |
| OpenAlex, for cited works | The title, work type, year, language, journal, topics, open access status, and publisher of each cited work |
| Register of publishing deals | The institution's current agreements from openaccess.nl, JCT and ESAC, OA Forward, and library staff, matched to the cited journals |
| Register of read agreements | The library's read agreements and subscriptions, taken from the library's budget list and its EZproxy platform list, matched to cited journals, sources, and publishers |

## What a citation means here

A citation is one entry in the reference list of a work by the university's researchers. Citations only partly show what researchers read. Researchers read works they never cite, and they cite works they read as a preprint, through a colleague, or in print.

## How citations are matched and grouped

1. A Pure work in the selected citing years counts when it has a confirmed OpenAlex record. Pure works whose DOI matches no OpenAlex record stay out, and the page reports the share that matched as coverage.
2. When one Pure work has more than one OpenAlex record, the browser merges their reference lists and counts each citation once. When OpenAlex holds no references for a work, the browser reads the reference list in the article's own full text in Europe PMC, when Europe PMC has an open copy. Every stored reference records which list named it.
3. Each cited work gets its journal, its parent publisher, and its current open access status.
4. A cited work is linked to the current publishing deal that covers its journal. When several active deals cover the journal, the one that ends last applies.
5. Separately, a cited work is linked to the read agreement that gives access to it. A read agreement can cover a list of journals, single sources such as a conference or a book series, or everything a publisher hosts of certain source types, optionally for certain publication years. A read-and-publish agreement also covers the journals of its publishing deal. When several read agreements match, a rule for a journal or source beats a rule for a publisher.

## Counting

- Counting unit. The switch below the headline numbers sets what every number on the page counts. References count every citation, so a work that five university works cite counts five times. Cited works count each referenced work once.
- Needs access. A reference needs access when the open access status of the cited work is in the selected levels, which is `closed` by default. You can add `bronze` (free on the publisher's website today, without an open licence) and `green` (free in a repository).
- Read access. A current read agreement covers the cited work, so researchers can read it through the library even when it is closed. The read filter selects works with or without read access.
- Publishing deal. A current publishing deal covers the journal of the cited work. A publishing deal says where researchers can publish open access, not what they can read. The publishing deal filter selects these works.
- Uncovered gap. A reference that needs access and has no read access. The **Overview** splits the gap by content kind, so that journal content, which a read agreement could cover, stands apart from books and from references without a known publisher.
- Content kind. Every reference has one kind. Journals and proceedings are articles, reviews, and conference papers with a known publisher. Books are books, chapters, reference entries, and everything on an e-book platform. The register of read agreements has no rules for e-books yet, so the **Gaps** view shows books in their own section. Not attributable covers references with an unknown publisher or with a repository as their only source.
- Age of a reference. The citing work's publication year minus the cited work's publication year. The age can be negative, because a preprint or an article published online ahead of its issue can have an earlier year than the work it cites. The age is empty when either year is missing.
- Relative share. When you select a faculty or group, the **Journals & sources** tab and the **Units** view compare each journal's share in your selection with its share in the whole university. A value above 1 means your selection cites the journal more than the university does on average. A journal with fewer than 20 references in the selection gets no value, because a few citations would give extreme ratios.

## Citing years

The **Overview**, **Gaps**, and **Agreements** views show the last three complete citing years by default, because current agreements should be judged on current reading. The **Units** and **Explore** views show every citing year the browser has collected. The year control at the top of the page overrides both defaults.

The last complete citing year is the previous calendar year, unless the data is fixed to an earlier year. The year control has an **Include … (incomplete)** checkbox, which names the later years. Without it, every range of citing years ends at the last complete year: a shared link or a typed range that goes further is cut back, and a range that starts after the last complete year selects nothing. With the checkbox selected, the page adds the later years, and the label of the period ends with "includes …, incomplete".

## Filters

- Own work. Marks references to the institution's own confirmed publications. Use this filter to separate self-citations from reading of other work.
- Clean data. By default the page leaves out cited items that OpenAlex marks as retracted or as paratext, such as abstracts and errata. Turn the filter off to include them.
- Organisational units. A citing work belongs to the research groups, faculties, and institutes recorded on it in Pure at the time of publication. When the work records no unit at a level, the current Pure profiles of its university authors decide. The unit filter, the faculty counts, and the **Units** view all use this rule.

## Groups without a known status or publisher

- Unknown publisher. The browser has no metadata for the cited work yet, OpenAlex lists no source for it, or the source has no publisher.
- No publisher. The cited work's main source is a repository, such as arXiv, PubMed, SSRN, or Zenodo, or its OpenAlex record leads up to a university instead of a publisher. Many of these are journal articles whose journal OpenAlex didn't identify, so some of them are closed. They stay in all totals as one row, which lists the repositories when you open it.
- Unknown status. The browser hasn't fetched the cited work yet, or OpenAlex has no record of it. Works with an unknown status or publisher stay in the totals, so that shares add up to 100%.

## Views on the page

- **Overview**. Three cards count the references that need access, the share of those with read access, and the share without. The **All references** bar shows every reference in the selection: the open access groups first, then the references that need access, split into covered and uncovered. One bar per content kind repeats the split for journals and proceedings, books, repository records, and unknown publishers. The chart per year shows the open access groups and the covered and uncovered references as a share of all references with a known status. The dashed part is the incomplete year. The data quality panel states how many citing works have a reference list and a unit at the selected level, and that the register has no rules for e-books yet.
- **Gaps**. The deal scenario panel estimates what a new read agreement would cover. Choose publishers, and the panel shows the share of the uncovered journal and proceedings references that an agreement with them would cover. It leaves out books and references without a known publisher and says how many.
- **Agreements**. Lists every current read agreement, sorted by the number of references that need access that it covers. For each agreement, the table shows its kind (read only, or read and publish), the covered references and their share of all references that need access, the trend per citing year, the number of citing works, the number of faculties they come from, the median age of the cited works, and a link to the publisher's publishing deal if there is one. Two columns cover the publisher as a whole: the open access share of all references to that publisher in the selection, and its trend per citing year, with the change between the first and last complete year. Select a row to filter the page to that publisher.
- **Open access**. Shows per year how much of the cited literature is open today, split into gold, diamond, hybrid, bronze, and green, and how much reading depends on a read agreement. Three cards cover the last complete year: the open share, the share that depends on read agreements, and the change in that share in percentage points since the first year. The chart can follow the citing year or the publication year of the cited work, and show shares or counts. On the publication year axis, works published before 1990 are left out of the chart and counted separately. The table repeats the open share and the dependence on read agreements per faculty, institute, research group, publisher, or read agreement, with a trend and the change between the first and last complete year. A cell with fewer than 30 references of known status stays empty. The open access status is today's status, so a trend by citing year shows how much of what researchers cited in a year is open now.
- **Units**. Describes one faculty, research group, or institute per citing year: its citing works, references per work, the share that needs access, the share with read access, the age of cited works, and how much its mix of cited journals changes from year to year.
- **Age of cited works**, under **Explore**. Shows, for each citing year, how old the cited works were. A grid counts references by citing year and by the publication year of the cited work, from 1990 on. Next to it, bars divide each citing year's references into age groups (younger than 0, 0 to 1, 2 to 5, then groups of five years up to 21 or more), and a line shows the median age. References older than a threshold you choose are marked, and the page states their share. References without a publication year are left out.
- **Co-citation**, under **Explore**. Two journals are co-cited when one university work cites both. Choose a journal, and the tab ranks the journals most often co-cited with it under the current filters, for example within one faculty. The score divides the number of citing works the two journals share by the square root of the product of their citing works, so that large journals don't dominate. Next to this list, the tab shows the journals that the browser finds similar by text, so that you can compare both methods.
- **Citing works**, under **Explore**. Lists the university's own works with their number of references and their journal. It reports per year how many Pure works have a DOI, an OpenAlex record, and a reference list. It also sums up the citing works per journal, with their references and the share a read agreement covers.

## Downloading references

On the **Citing works** tab you can download every reference as a spreadsheet or a CSV file, for the whole selection or for a list of DOIs that you paste. The spreadsheet has these sheets:

- `references` has one row per reference, with the journal title and ISSN-L of both the citing and the cited work.
- `per_doi` has one row per citing work, with its cited journals in one cell, separated by ` ¦ `.
- `citing_journals` has one row per journal of the citing works.
- `coverage` has the coverage counts per year.
- `about` has notes on the download.
- `unmatched` appears only for a list of DOIs and lists the DOIs that gave no rows.

A conference paper or a book chapter has no journal. Its row has the name of its OpenAlex source, such as the proceedings or the book series, and an empty ISSN-L.

One download holds at most 750,000 references as a spreadsheet, which is about four citing years for the whole university, or 250,000 references as CSV. The browser refuses a larger selection. Narrow the citing years or the units, and try again.

## What the data doesn't cover

- A cited work that OpenAlex doesn't know stays unknown, because the reference list only gives its identifier.
- OpenAlex reference lists are incomplete, especially for conference papers and older works. When OpenAlex holds no references for a work, the browser reads the list in the article's own full text in Europe PMC. The coverage line on the page says how many lists came from OpenAlex and how many from Europe PMC. A work without a list is in one of three states: the article's own document lists no references, Europe PMC has no readable copy (no open full text, withheld by the publisher, or not a full article), or the list was not read yet.
- Textbooks, reference works, and datasets that researchers read without citing don't show here.
- The open access status is the status on the day the browser last fetched the cited work, not the status when the citing work was written. For deciding about reading access today, the current status is the one you need.
- Read access only covers the read agreements in the register. Until the library's holdings in KBART format are loaded, an agreement from the EZproxy platform list counts as covering everything on the platform. Exceptions for single titles and limits on older volumes can therefore be missing.
- An earlier estimate said that OpenAlex holds about 94% of the references that Crossref lists, from a one-off sample of the university's articles from 2024 with open references in Crossref. A backfill measures coverage differently: for every citing work it records which source gave its reference list, or why none could be read, and the page counts those outcomes. A reference counts only when OpenAlex knows the cited work, whichever list named it, so a reference that only the article's own list names and OpenAlex lacks stays out of every number.
