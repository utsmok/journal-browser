# Cited literature v2: views per question

Status: approved by the owner on 2026-12-04 after the frontend review in the gitignored `.audit/2026-12-04-cited-frontend-review/REPORT.md`. The plan replaces the eight dimension tabs with views that each answer one question, adds two data fixes, and keeps every existing endpoint that a view still uses.

## Readers and questions

The readers are information specialists who report bibliometrics and advise on the library budget for reading and publishing deals. The page answers four questions, one per view:

| View | Question |
|---|---|
| Overview | How much of the closed literature our researchers cite do the read agreements cover, and what is the uncovered part made of? |
| Gaps | Which journals, publishers and books without read access do our researchers cite most, and what would a new agreement cover? |
| Agreements | How much closed literature does each read agreement serve, and which agreements serve little? |
| Units | How does one faculty, research group or institute cite, how does it differ from the university, and did it change over the years? |

A fifth view, Explore, keeps the analyst tools: the publisher and journal tables, cited works, citing works with the reference downloads, co-citation, yearly trend and age.

## Data changes

### Content kind of a reference

Every reference gets one content kind, derived from the cited work:

| Kind | Rule, applied in this order |
|---|---|
| `unknown` | No publisher lineage (`top_publisher_id IS NULL`) |
| `repository` | `top_publisher_id = 'no-publisher'` or `source_type = 'repository'` |
| `book` | `work_type IN ('book', 'book-chapter', 'reference-entry')` or `source_type = 'ebook platform'`; a conference paper in a book series stays `serial` |
| `serial` | Everything else: journal articles, reviews, conference papers and the rest with a known publisher |

`unknown` and `repository` together are "not attributable to a publisher". They stay in every total. Books stay in every total too, but the Gaps view shows them in their own section, because the read register has no e-book rules yet (WorldCat holdings will fill that later).

The kind is a filter (`kind`, multi-value, default all kinds) and a column in `cited_reference_facts` and `cited_reference_rollup`, computed by the projection step.

### Units from the work, not from the author's current profile

The units filter used the author's current Pure profile (`authors.research_group`, `authors.faculty`, `authors.institute`). 5,675 of 21,978 citing works (26%) had no author with a research group, mostly because the author left UT or sits under an institute. Pure records the organisational units on each work instead (`work_pure_authors.affiliations`, organisation uuids at publication time). 20,259 of the 21,978 citing works (92%) carry a UT department under a faculty there, against 16,303 (74%) through the profiles.

New table `cited_work_units (institution_id, pure_uuid, level, unit)`, rebuilt by the cited-works projection step:

- `group`: every affiliation org whose parent chain (`pure_org_parents`) reaches a UT faculty and that is not itself a faculty or the university.
- `faculty`: the faculty above each group, and any affiliation that is itself a faculty.
- `institute`: every affiliation org typed `institute` (MESA+, DSI, TechMed and the others in the institute set the authors harvest already uses).
- A work with no unit at a level has no row at that level. The units facet's "none" counts works without any row at that level, not works with one unaffiliated co-author.
- Fallback: when a work has no affiliation at a level, use the current profile of its confirmed authors (the old rule), so no work loses a unit it had.

Every cited service that filters or groups by unit (`units` filter, the units facet, breadth by faculty, citing coverage per unit, co-citation, the per-DOI export's faculty column) reads this table. The authors pages keep their own definition.

## API changes

All under `/api/v1/{inst}/cited`, all honouring the existing filters plus `kind`.

- `GET /cited` (summary) adds:
  - `citing_works`: distinct citing works in the filter set (the explainer line used the university-wide count).
  - `access`: per kind, `{kind, references, needs_access, read_covered, uncovered}` where `read_covered` counts needs-access references with read access.
  - `access_by_year`: per citing year, `{year, needs_access, read_covered}`.
  - `unit_coverage`: when a unit level is in use, the share of citing works with a unit at that level.
- `GET /cited/agreements`: one row per current read agreement: id, name, kind (`read_only` / `read_publish`), evidence, publisher name, linked publishing deal brief, `references`, `needs_access_served` (needs-access references whose `read_deal_id` is this agreement), share of all served needs-access references, `citing_works`, `faculties`, `groups`, `median_age`, `trend` (needs-access served per citing year). Sortable by `needs_access_served` both ways. CSV twin `agreements.csv`.
- `GET /cited/unit-profile?level=&unit=`: per citing year `{year, citing_works, references, refs_per_work, needs_access_share, read_covered_share, median_age, oa}`; top journals for the unit with `relative_share` against the university (journals with at least 20 references in the unit); journal-mix change: `periods` (first and second half of the unit's citing years, or `pa`/`pb` year ranges when given) with per journal the share in each period and the change in percentage points; `mix_similarity` per year: cosine similarity of the unit's journal shares with the previous year.
- `GET /cited/scenario`: Pareto ranks publishers by uncovered needs-access references of kind `serial` (not by needs access), and the response states `excluded` counts for `unknown`, `repository` and `book`.
- Publishers rows: `growth` stays a fraction; the frontend formats it. A row without a publisher (`unknown`) carries no named deal.

## Frontend

Tabs: Overview, Gaps, Agreements, Units, Explore. Explore has sub-tabs Publishers, Journals, Cited works, Citing works, Co-citation, Trend, Age, each the current component.

Default citing window: Overview, Gaps and Agreements default to the last three complete citing years (2023 to 2025 on 2026-12-04), because current deals are judged on current reading. Units, Trend and Age default to all harvested years. An explicit `cy` in the URL or the top-bar year lens overrides both. The window shows as one labelled control; the separate badge goes.

### Overview

- Three cards on the needs-access base: needs-access references (and their share of all references); covered by read access as a share of needs access; without read access, with its split into journals and proceedings, books, and not attributable.
- One horizontal bar per kind: needs access split into covered and uncovered.
- Read coverage of needs access per citing year (line, axis scaled to the data).
- A data-quality panel with numbers: citing works with a reference list, unit coverage when a unit is selected, and the register's limits (no e-book rules).
- Publishing deals leave the headline. Publish-only deals appear only as a filter; read-and-publish agreements are part of read access.

### Gaps

- Journals and proceedings without read access (kind `serial`), grouped by publisher with an expandable journal list, sorted by uncovered references, with whether the publisher already has a read agreement ("outside the agreement's collection") or none ("no agreement").
- Books, in their own section with the note that the register has no e-book rules yet.
- Not attributable, in its own section with the explanation of both causes.
- The deal scenario as a panel: pick publishers from the first list; cards and Pareto over uncovered `serial` references, with the excluded counts stated on the cards.

### Agreements

Table of `/cited/agreements`, default sort by needs-access references served, descending, with a toggle for ascending. Columns: agreement, kind, references served (needs access), share, trend sparkline, citing works, faculties, median age, publishing deal link. A row opens the existing publisher drawer filtered to the agreement's publisher. Link to the Deals page Read tab for the rules.

### Units

Unit picker (level, then unit). Per-year chart of citing works and references per work, a small-multiple row for needs-access share, read-coverage share, median age and open-access share, the top-journals table with relative share, and the journal-mix change table between two periods with the per-year similarity line. The number of citing works per year shows under every chart, so readers can judge noise.

### Fixes that ship with v2

- `fmtGrowthPp` multiplies the fraction by 100.
- Share charts scale the y-axis to the data.
- The age heatmap goes; the age histogram splits by read access (covered, uncovered, open) instead of open-access colour.
- Relative share needs at least 20 references in the selection.
- The sources box names the read register.
- One term per concept: "read access" and "read agreement"; "publishing deal" only for open-access publishing deals.
- "No publisher" explanation: repository records, partly closed, whose journal OpenAlex did not resolve.

## Marco page

Keep the page; switch its faculty lists to the work-level units, apply the 20-reference floor, and explain in Dutch that faculty membership now comes from the organisational units on each publication.

## Backfill

The citing window extends to 2010 (`JB_CITED_WORKS_FROM_YEAR=2010` in `.env`). The backfill run started on 2026-12-04 by hand.

## Addendum (2026-12-04): open access and the need for read agreements

Question: how much of what our researchers cite can they read without a read agreement, and is that changing? Per citing year (or per publication year of the cited work), per unit, per publisher and per read agreement, with the open access split.

A first look at the rollup (citing years 2020 to 2025, all references): gold, diamond and hybrid rose from 16% to 31%, green stayed near 19%, and closed references with read access fell from 45% to 33%.

### API

`GET /api/v1/{inst}/cited/oa-trend`, standard filters plus `unit`, and:

- `axis`: `citing` (default, citing year) or `published` (publication year of the cited work, 1990 onward; older works are left out of the series and counted in `earlier`).
- `rows`: `faculty` (default), `group`, `institute`, `publisher` or `agreement`; `rows_limit` (default 25, max 100), rows ranked by references.

Response:

- `axis`, `years`, `earlier` (references before 1990 on the published axis, else 0).
- `series`: per year `{year, references, known, oa: CitedOaSplit, needs_read, needs_uncovered}`. `known` excludes the unknown status. `needs_read` counts references that need access (the `need` switch) and have read access; `needs_uncovered` those without.
- `rows`: `{key, name, references, open_share: [float|null per year], reliance: [float|null per year], open_first, open_last, reliance_first, reliance_last}`. Shares divide by `known`. `open` means not needing access under the `need` switch. `reliance` is `needs_read / known`: the part of reading that depends on an agreement. A year with fewer than 30 known references in a row is null. `*_first` and `*_last` average the first two and last two complete years (the current year is incomplete and left out).
- For `rows=agreement`, a row is a read agreement and its references are the ones that agreement covers, so `reliance` is the part of the agreement's covered references that is closed (the part researchers could not read without it).

### Frontend

A tab "Open access" between Agreements and Units, default window all harvested years. Three cards for the last complete year (open share, reliance on read agreements, change in reliance since the first year in percentage points), a 100% stacked area per year (gold, diamond, hybrid, bronze, green, needs access with read access, needs access without, with unknown left out), an axis toggle, and a rows table with a level selector, two sparklines and the two changes. Clicking a row sets the matching filter, so faculty by publisher combinations come from filter plus rows. A note says that open access status is today's status, so a trend by citing year shows how much of what researchers cited in a year is open now.

## Addendum (2026-12-09): the journal of the citing work

Marco asked for the journal title and ISSN-L of the UT articles that cite, next to those of the cited works, so that a pivot can cross the citing journal against the cited journal.

### API

- `GET /api/v1/{inst}/cited/citing`: each row gains `journal_title` and `issn_l`.
- `GET /api/v1/{inst}/cited/citing-journals` and `.csv`: one row per journal of the citing works inside the filters, `{issn_l, title, citing_works, references, references_per_work, cited_journals, read_covered_share}`, ordered by citing works, then references, then title. `cited_journals` counts the distinct cited journals and other sources. The rows add up to the filtered works and references.

### Where the journal comes from

`works.journal_issn_l` is a foreign key to `journals`, so a work with an ISSN-L always has a catalogue title. On 2026-12-09 UT had 52,249 citing works with references. 41,606 carry a journal ISSN-L, 5,833 carry no ISSN-L but a named OpenAlex source (`openalex_works.venue_name`), and 4,810 carry neither. A work without an ISSN-L takes the name of its OpenAlex source, the rule the author and unit publication lists already use (`services/authors.py`, `services/orgunits.py`). That source is often not a journal. The two largest are "University of Twente Research Information" (654 works) and "Springer eBooks" (356). A pivot on `citing_journal_title` reproduces the citing-journals table, which groups by ISSN-L and source name. Works with neither share one row, printed as `[no journal]` in the CSV and the workbook.

### Export

The references sheet gains `citing_journal_title` and `citing_issn_l` after `citing_type`. The per_doi sheet gains `journal_title` and `issn_l` after `type`. A sheet `citing_journals` after per_doi repeats the endpoint's rows for the export's filters and DOI list. Sheet order is references, per_doi, citing_journals, unmatched (with a DOI list), coverage, about.

### Frontend

The Citing works tab shows a Journal column in the works table, with the title linked to the journal page, and a "Citing journals" table between the harvest coverage and the downloads. The endpoint returns every row, so the table sorts and pages in the browser. The Marco page lists the new sheet.
