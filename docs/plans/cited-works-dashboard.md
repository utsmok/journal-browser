# Design plan for the cited works dashboard

Status: implemented on 2026-12-02 (the `feat(cited-works)` commits on `main`, from `ceedf26`); this document is the approved plan. The tab layout later became the per-question views of [cited-works-v2.md](cited-works-v2.md). It was written on 2026-12-02 against `main` at `0738210`. The data it reads is planned in [cited-works.md](cited-works.md). Numbers marked as measured come from the live database or from the OpenAlex probes described there. The page also carries a provenance section and a CSV download per tab, which the library asked for during the build.

What changed during the build:

- Header: the subtitle became "by publisher, imprint and journal". The coverage line reads the harvest window from the summary (`coverage.from_year`) and does not follow the year filter. While the backfill runs, the page shows a notice that trend, growth and share figures are provisional.
- Publishers tab: the deal label on a row names the deal with the most references, with the latest end year only as tiebreaker. Cited works whose primary source is a repository, or whose lineage roots at an institution, share one "No publisher" row with its open access split, while "Unknown publisher" stays for missing metadata. Scenario picks exclude both special rows.
- Trends: smoothing offers None, Single year and Three-year mean. Breadth is references per 1,000 citing works.
- Journals tab: it carries no quartile or DOAJ column.
- Works tab: a `fetched` filter drops cited works whose metadata is not fetched yet.
- Counting: the Unknown OA group is permanent, because a 404 work never gets metadata. The 89% author-link share is not shown under the filter.

Open questions 3 and 4 of [cited-works.md](cited-works.md) were resolved during the build: own works stay in by default behind the exclude filter, and the page is public like Collaborations, gated by `JB_ENABLE_CITED_WORKS`.

## Summary of decisions

| Topic | Decision |
|---|---|
| Route | `/{inst}/cited`, a second entry in the Data Explorer menu after Collaborations |
| Page title | "Cited literature", with the subtitle "What UT researchers cite, by publisher, journal and access" |
| Audience | Library staff who decide which reading deals to negotiate |
| Main question | For each publisher, how much does UT cite, how much of it is closed, and is it already covered by a deal |
| Counting unit | References by default; a switch offers distinct cited works, citing works and citing authors |
| Tabs | Publishers, Trends, Age, Journals, Works, Scenario |
| Filters | One sidebar for the citing side and the cited side, in the URL, shared by every tab |
| Charts | Hand-written SVG components, as the rest of the app uses, extracted into `components/charts/` |
| API | `GET /api/v1/{inst}/cited/...` endpoints over `cited_reference_facts`, cached on the cache epoch |
| CSV | One backend CSV per tab, following `collaborationCsvHref` |
| Feature flag | `JB_ENABLE_CITED_WORKS`; the menu entry and the routes are hidden while it is off |

## 1. The user problem

The library pays for subscriptions and read-and-publish deals, and must decide which publishers to keep or add when budgets shrink. Usage statistics from publishers are incomplete and not comparable across publishers. What UT authors cite in their own papers is a measure the library can compute for every publisher in the same way.

A citation to a work only argues for a deal when the work is closed. A gold, diamond or hybrid article is readable without a deal, and a green copy in a repository is readable in its accepted version. The page therefore never shows a raw citation count without its open access split, and its default sort is the number of references to closed works.

Three more facts decide a deal and get their own views:

- Whether the demand comes from many authors and faculties or from one group. A publisher cited 2,000 times by one research group is a different case from one cited 2,000 times by 300 authors in all faculties.
- How old the cited works are. Reading deals usually cover current volumes; old content may be covered by perpetual access or backfile purchases.
- Whether a current deal already covers the journal. In the probe sample, 50% of all references pointed to journals in a current UT deal.

## 2. Counting

Every number counts over `cited_reference_facts` for the current filters. The counting unit is a page-level switch in the URL (`unit`):

| Unit | Definition |
|---|---|
| References (default) | Edges from a UT work to a cited work. A work cited by ten UT works counts ten times |
| Cited works | Distinct cited W-ids |
| Citing works | Distinct UT Pure works with at least one reference in the filter set |
| Citing authors | Distinct UT authors (`author_works`) of those citing works |

The citing-authors unit and the org-unit filter use `author_works`. On 2026-12-02, 21,788 of the 24,377 citing works (89%) had at least one linked UT author. The page states that share under the filter when either is in use.

Open access groups, used in every split:

| Group | OpenAlex statuses | Meaning for a deal |
|---|---|---|
| Open at the publisher | gold, diamond, hybrid | No deal needed |
| Free to read | bronze | No deal needed today, but the publisher can close it |
| Repository copy | green | Readable as a repository version, usually the accepted manuscript |
| Closed | closed | Needs a deal or another access route |
| Unknown | no fetched record yet, or 404 | Appears while metadata is missing; a 404 work stays unknown permanently |

The "needs access" measure is closed references. A switch adds bronze and a second switch adds green, so the reader decides whether a repository copy counts as access. Both switches are in the URL (`need=closed|bronze|green`).

## 3. Filters

The filter sidebar uses `FilterLayout` and `FacetGroupList`, with chips from `ActiveFiltersBar`. Facet counts drop their own dimension, as `services/facets.py` does for the publisher directory. Multi-value parameters are pipe-joined, as in `collab-params.ts`.

| Group | Filter | Parameter |
|---|---|---|
| Citing side | Citing year range | `cy=2020-2026` |
| | Faculty or org unit, with the level switch from Collaborations | `level`, `unit_names` |
| | Citing work type (Pure type) | `ctype` |
| Cited side | Top-level publisher | `pub` (OpenAlex P-id) |
| | Imprint (host organisation) | `imprint` |
| | Journal or other source | `src` |
| | Source type: journal, conference, book series, ebook platform, repository | `stype` |
| | Work type: article, review, book, book chapter, conference paper, preprint and others | `wtype` |
| | Publication year range of the cited work | `py` |
| | Age at citing, in years, as a range | `age` |
| | Open access group, as in section 2 | `oa` |
| | Licence (CC BY, CC BY-NC, other OA, none) | `lic` |
| | Field and domain of the primary topic | `field` |
| | Covered by a current deal: yes, no | `deal` |
| | Language | `lang` |
| | Hide retracted works and paratext (default on) | `clean` |
| | Leave out UT's own works (`cited_is_own`; default off, see question 3 in [cited-works.md](cited-works.md)) | `own` |

The global year control (`useYearRange`) sets the citing year range, so the page follows the year the user picked elsewhere in the app.

## 4. Page layout

### 4.1 Header

The header shows the subtitle, a one-sentence note that a citation is a proxy for reading, and a coverage line built from `citing_work_refs`, for example: "Based on 24,377 of 30,196 UT works from 2020 onward that OpenAlex matched; N of them list references." During the backfill the line adds "Metadata fetched for N of M cited works."

Below it, a strip of five numbers for the current filters: references, distinct cited works, publishers, the share that needs access, and the share in journals of current deals.

### 4.2 Publishers tab (default)

A table with one row per top-level publisher. A row expands to its imprints, and an imprint expands to its top ten journals. The tree is built from `publisher_lineage`, so a three-level lineage shows three levels.

| Column | Definition | Sortable |
|---|---|---|
| Publisher | Root name, with the number of imprints | yes (name) |
| References | In the selected unit | yes |
| Share | Of all references in the filter set | yes |
| Needs access | Count and share of the row, per the `need` switch | yes (default, descending) |
| OA split | Stacked bar with the groups from section 2, using the `--oa-*` colours | no |
| In current deal | Share of the row's references in deal journals, with the deal name and end year | yes |
| Breadth | Distinct citing authors and the number of faculties | yes |
| Median age | Median of `age_years` | yes |
| Trend | Sparkline of references per citing year | no |
| Growth | Change of the yearly share between the first and last two citing years | yes |

A row links to a publisher drawer with a hierarchy tree, references per year split by OA group, the top journals, the age histogram, the top citing faculties, and the current deals that `deals.publisher_id` or the deal journals link to it. Paging uses `Pager` with 50 rows. The CSV holds every row of the filter set with all columns, imprint rows included.

Sort options: needs access (default), references, share, deal coverage, breadth, median age, growth, and name.

### 4.3 Trends tab

A line chart of the selected measure per citing year, one line per publisher. The controls are:

| Control | Options |
|---|---|
| Series | Top 5, 10 or 20 publishers by the current sort, or a hand-picked list from a search box |
| Measure | References, share of all references, references per 1,000 citing works (normalises for growth in UT output), needs access, share that needs access |
| Split | None, or stacked by OA group for one publisher |
| Smoothing | None or a three-year rolling mean |
| Other | A toggle that adds an "All other publishers" line |

A second chart under it shows the share of all references by OA group per citing year, so the reader sees whether UT increasingly cites open work.

The citing years 2020 and onward give six or seven points per line. The chart marks the current year as partial, because UT works of the current year are still being added to Pure.

### 4.4 Age tab

Three views of `age_years` answer the question of how old the cited works are.

1. A histogram of references by age in years (0 to 30, and "older than 30"), split by OA group. A slider sets a backfile threshold N (default 10 years), and the chart reports the share older than N years.
2. A heatmap of citing year against cited publication year, with the cell shading on a logarithmic scale. Rows are citing years and columns are publication years from 1990 onward, with an "earlier" column.
3. A table per publisher with the median age, the 25th and 75th percentile, the share older than the threshold, and the share in the threshold window that is closed. The last column is the one a deal on current volumes would cover.

### 4.5 Journals tab

The Publishers table at journal level, with the same columns, plus the journal's quartile and DOAJ status from `journals` when `journal_issn_l` resolves. A journal row links to the existing journal page when the journal is in the app. Sources that are not journals (conference series, book series, ebook platforms) appear with their source type.

### 4.6 Works tab

A list of the most-cited works in the filter set: title, year, type, source, publisher, OA group with a link to `oa_url` when it exists, licence, number of citing UT works and number of citing authors. The CSV exports the full filter set, not one page. A large export streams, as the partner works CSV does.

### 4.7 Scenario tab

The reader picks publishers, and the page reports what share of the "needs access" references in the filter set they cover, both with and without the publishers already covered by current deals. A Pareto curve shows the cumulative share of "needs access" references against the number of publishers, sorted by size, with a marker for the picked set.

Each reference has exactly one top-level publisher, so the numbers add up per publisher and the page computes the scenario in the browser from the Publishers response. The tab needs no new endpoint, and the picked set is stored in the URL (`pick`), so a scenario can be shared.

## 5. API

All endpoints live in a new router, `routers/cited.py`, under `/api/v1/{inst}/cited`, with the logic in `services/cited/` (`filters.py`, `facets.py` and `__init__.py`, as for collaborations). They read `cited_reference_facts` only, with joins to `author_works` for the author unit and org-unit filter, to `openalex_publishers` for names, and to `deals` for deal names. Every endpoint takes the filter parameters of section 3 through one dependency that builds a frozen `CitedFilters` dataclass, as `collaboration_filters` does.

| Endpoint | Returns |
|---|---|
| `GET /cited/summary` | Coverage line, header numbers, facets |
| `GET /cited/publishers` | Publisher rows with nested imprints (journals on request), sorted and paged; `unit`, `need`, `sort`, `dir`, `offset`, `limit` |
| `GET /cited/publishers/{p_id}` | Drawer data: hierarchy, per-year OA split, top journals, age histogram, faculties, deals |
| `GET /cited/trend` | Series for the Trends tab; `series=top:10` or `series=P1\|P2`, `measure`, `split`, `smooth` |
| `GET /cited/age` | Histogram, heatmap cells and per-publisher percentiles; `threshold` |
| `GET /cited/journals` | Journal rows, sorted and paged |
| `GET /cited/works` | Cited work rows, sorted and paged |
| `GET /cited/{tab}.csv` | One CSV per tab for the full filter set |

The responses are aggregates, so their sizes stay small: about 1,500 publisher rows with a few dozen bytes per number (estimate). Smoothing and the per-1,000 normalisation happen on the server, so the CSV holds what the chart shows.

Performance target: 500 ms for an uncached request at the 95th percentile. The facts table has about 1.2 million rows (estimate), and Postgres aggregates that in a few hundred milliseconds with indexes on `(institution_id, citing_year)`, `(institution_id, top_publisher_id)` and `(institution_id, journal_issn_l)` (estimate). Answers are cached in `SWR_CACHE` keyed on the cache epoch, which the projection step bumps. If the target fails on the real data, the fallback is a rollup table per (institution, citing year, publisher, imprint, journal, OA group, age bucket, deal) that answers every view except the author unit and the Works tab. The rollup is not built up front.

After the router lands, `scripts/dump_openapi.py` and `npm run generate` refresh `openapi.json` and `lib/api-types.ts` in the same commit.

## 6. Frontend structure

| File | Content |
|---|---|
| `app/[inst]/cited/page.tsx` | Server seed with `fetchForRender` and `<Seeds>`, as for collaborations |
| `app/[inst]/cited/page-client.tsx` | Filter state, `FilterLayout`, `PageTabs`, unit and need switches |
| `components/cited/cited-params.ts`, `use-cited-params.ts` | URL read and write functions, following `collab-params.ts` |
| `components/cited/publisher-table.tsx` | Tree table with manual sorting, following `PartnerTable` |
| `components/cited/publisher-drawer.tsx` | Drawer from section 4.2 |
| `components/cited/trend-tab.tsx`, `age-tab.tsx`, `journals-tab.tsx`, `works-tab.tsx`, `scenario-tab.tsx` | One file per tab |
| `components/charts/line-chart.tsx`, `heatmap.tsx`, `histogram.tsx`, `sparkline.tsx` | New SVG chart primitives with hover values and keyboard focus |
| `hooks/use-api.ts`, `lib/api.ts`, `lib/query-keys.ts` | `useCited*` hooks, request builders, query keys |
| `messages/en/cited.json` | Strings; `tests/i18n-keys.test.ts` checks them |
| `components/site-nav.tsx` | Menu entry in `DataExplorerMenu` |

The app draws its charts by hand in SVG (`OaTrend`, `OrgTypeTrend`, `GeoTrendChart`) and has no chart library. The plan keeps that rule. A multi-series line chart with hover values is the one new primitive of any size, and the existing `OrgTypeTrend` already solves the scaling and the stacked areas. Moving the primitives into `components/charts/` lets the collaborations page reuse them later.

Tests: Vitest for `cited-params.ts` (round trip of every parameter), the scenario arithmetic, and the age percentiles; pytest for the filters, the unit switch, the facet counts with the own dimension dropped, and the deal column on a fixture database.

## 7. Phases

| Phase | Content | Depends on |
|---|---|---|
| A | Router, services and tests on a fixture database | Migration from [cited-works.md](cited-works.md) |
| B | Page shell, filters, Publishers tab with drawer, CSV | A |
| C | Trends and Age tabs with the chart primitives | B |
| D | Journals, Works and Scenario tabs | B |
| E | Performance check on the full live data, menu entry, flag on | Backfill done, C, D |

The backfill writes data from the first hour on, so phases A to D are built and checked against live partial data instead of fixtures alone.
