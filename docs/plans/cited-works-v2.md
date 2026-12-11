# Cited literature v2: views per question

Status: approved by the owner on 2026-12-04 after the frontend review in the gitignored `.audit/2026-12-04-cited-frontend-review/REPORT.md`. The plan replaces the eight dimension tabs with views that each answer one question, adds two data fixes, and keeps every existing endpoint that a view still uses.

Implementation state on 2026-12-11: the views, data changes and API changes of the main plan shipped in `7ddf8ec` and `08083e9`. The open access addendum shipped in `a4dadc9`, and the citing-journal addendum in `0c08618`. The last addendum (complete citing years, open access per publisher, age mix and explainers) shipped in `0d55eee`, `d4420fb`, `5074372` and `e58f1f8`. `docs/plans/implementation-2026-12.md` scheduled it together with `docs/plans/web-sources-apis.md`.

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

`cited_work_units` reads `pure_org_parents`. On 2026-12-09 two EEMCS departments, Stochastic Operations Research and Discrete Mathematics and Mathematical Programming, have no parent row (`docs/plans/web-sources-apis.md`, section 1). Their works reach no faculty until the edges are back and the cited projection step has rebuilt `cited_work_units`.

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

## Addendum (2026-12-09): complete citing years, open access per publisher, age mix and explainers

Five requests from the owner: count complete citing years only, show open access per publisher on the Agreements table and on the Overview, show the age of what each citing year cites and absolute numbers next to shares, explain every column and card, and align the styling with the journals table. The owner approved the decisions in section 1 on 2026-12-09. Nothing is implemented at the time of writing. Section 8 slices the work.

Section numbers refer to this addendum. Every file name, symbol, count and live value was checked against the tree at `bf01bb8` and against the live deployment on 2026-12-09. Line numbers locate a symbol. When a number is off, search for the symbol.

### 1. Decisions and defaults

| No. | Question | Decision |
|---|---|---|
| 1 | Last complete citing year | The previous calendar year, or lower when `JB_CITED_COMPLETE_THROUGH_YEAR` is set. The current calendar year is never complete. |
| 2 | Open access numbers in the Agreements table | Every reference to the publisher in the selection, not only what the agreement serves. |
| 3 | Header case | Fixed in the shared `TableHead`, so every table in the app becomes sentence case. |
| 4 | Explainers | One hint component for the whole app, with a visible affordance. |
| 5 | Overview chart | The per-year line is replaced by a stacked chart of open, covered and not covered. |
| 6 | Start | On a clean tree, after the cache and warm-up work. That work landed on 2026-12-09. |

Defaults that hold unless the owner changes them:

- "Open" follows the "Counts as needing access" switch. With the default switch, gold, hybrid, diamond, bronze and green are open.
- The open access trend in the Agreements table follows the citing window, so the default shows three years.
- The published-year axis of the Open access tab always ends at the last complete year, also when the incomplete citing year is included.
- The age overview lives in Explore, view "Age", with a one-line pointer from the Open access tab.
- The Marco page and its downloads follow the same rule as the dashboard. Its download links carry `partial` when the dashboard URL has it, so a download opened from a dashboard with the box ticked includes the incomplete year. The owner confirmed this on 2026-12-09.
- The cache keys hold the resolved citing range, not `partial`. `_first_last` and `_growth` read `last_complete_citing_year()` from the clock, so on January 1 cached entries keep the old cut until the next data epoch bump. The nightly wave bumps the epoch, so the stale window is at most one night.

Three design choices carry decisions 1 and 4. The owner approved them on 2026-12-09:

- **A `partial` URL parameter (section 3).** A setting can pin the last complete year, so the browser cannot know where the complete years end before the first request returns. One parameter lets the API enforce the rule for every caller, and lets the page state be shared in a link.
- **Ranges are capped, typed years opt in (section 3).** Without `partial` the page never requests a citing year above the last complete year. With `partial` every range is used as given. A range that someone types with a higher end year switches `partial` on. A pasted link or the year control in the site header is capped while `partial` is off, and the label shows the capped range.
- **The hint mechanism (section 6).** The platform-native route needs two polyfills and a shim in December 2026. The plan uses one small component on the Popover API instead.

### 2. Step 0: start conditions

1. `git status` is clean, and both plan files are committed. The cache and warm-up work landed on 2026-12-09 in `1db946b`, `bf01bb8` and `22b1b26`. It changed `services/cache.py`, every `services/cited/*.py`, `main.py`, a new `warm.py` and `tests/conftest.py`. `22b1b26` rewrote `_cited_requests` in `warm.py` to warm both counting units.
2. Re-read those files before editing them. The cache pattern to follow is `cache_build` (section 11).
3. The baseline is green before any change. Backend: `uv run pytest -q` (Postgres on 5433), `uv run ruff check src tests jobs scripts`, `uv run ruff format --check src tests jobs scripts`, `uv run ty check src jobs tests scripts --exit-zero-on-warning`, `uv run lint-imports`. Frontend: `npm run test`, `npm run lint`, `npm run format:check`, `npm run lint:cycles`, `npm run build`.
4. The symbols of section 11 exist as described. A missing one means the other workstream renamed it. Adjust the plan, not the code.

### 3. Request 1: complete citing years only, by default

#### Behaviour

- The last complete citing year (`complete_max`) is the previous calendar year, or `JB_CITED_COMPLETE_THROUGH_YEAR` when that setting is lower. A setting above the previous calendar year is ignored.
- Without `partial`, every `/cited` endpoint counts citing years from `cited_works_from_year` (2020 by default, 2010 on the live host through `JB_CITED_WORKS_FROM_YEAR`) up to `complete_max`. An explicit `cy` is cut at `complete_max`. A `cy` that starts above `complete_max` selects nothing, like `cy=2030`.
- With `partial`, the `cy` range is used as given on every tab and in every form the API accepts: one year (`2026`), a closed range (`2021-2023`) and open ends (`2021-`, `-2026`). The same holds for a `cy` in the URL, for the year control in the site header and for the sidebar inputs. The default range runs up to the current calendar year.
- First and last year averages (`_first_last`) and publisher growth (`_growth`) never count years above `complete_max`, with or without `partial`.
- A checkbox "Include {years} (incomplete)" sits next to the citing-window label in the page header. It is on exactly when `partial` is in the URL. `{years}` is the citing years above `complete_max` that have data: one year ("2026"), or a span ("2023 to 2026") after a pin. It is the current year when the data has none.
- Ticking the box adds `partial` to the URL. For a range that the page owns, a `cy` in the URL or the view's default window, an end at `complete_max` becomes the current year. The year control in the site header keeps its own end. Clearing the box removes `partial`. A page-owned range that then ends in the current year ends at `complete_max` again, and a range equal to the view's default window is dropped from the URL.
- Without `partial`, the page caps every citing range at `complete_max` before it requests: a `cy` in the URL and the year control in the site header. The label shows the capped range.
- Typing an end year above `complete_max` in the sidebar's citing-year inputs writes that range together with `partial`.
- The citing-window label ends with "includes {years}, incomplete" when the active range includes a year above `complete_max`. Its "all years" range ends at `complete_max` unless `partial` is set, and reads "(default: all complete years)".
- The notes "The last citing year is incomplete because {inst} works are still arriving" and the dashed tail in the Trend view appear only when the active range includes a year above `complete_max`.

The default window of Overview, Gaps and Agreements is the last three years up to `complete_max`, or up to the current year with `partial`. Until the summary has answered, the page uses the previous calendar year. When a pin makes the two differ, the first answer carries `complete_max`, the window is computed again and the queries run again. Without a pin nothing changes.

#### API

| Change | Where |
|---|---|
| New query parameter `partial` (bool, default false) on every `/cited` route, JSON and CSV, through the shared `cited_filters` dependency | `routers/cited.py` |
| `year_range` of `GET /cited` gains `complete_max` (int). `min` and `max` stay the unfiltered extent of the data. | `schemas/cited.py` `CitedYearRange`, `services/cited/summary.py` |
| New setting `cited_complete_through_year: int \| None = None`, env `JB_CITED_COMPLETE_THROUGH_YEAR` | `config.py` |
| On the published axis, `/cited/oa-trend` drops publication years above `complete_max` | `services/cited/oa_trend.py` |
| Heatmap `x_years` runs from `HEATMAP_FROM_YEAR` (1990) to the last publication year present in the filtered cells, not to the current calendar year | `services/cited/age.py` |

`year_range` is built in `_summary_rest` (`CitedYearRange(min=years[0], max=years[1])`). `years` comes from `_q_years`, which applies no filters, so an empty selection still returns the range.

#### Backend

| File | Change |
|---|---|
| `config.py` | The setting, after `cited_works_from_year` (line 244), with a comment that says when to set it. |
| `services/cited/filters.py` | `last_complete_citing_year()` and `resolve_citing_years(parsed, *, partial)` with the rules above. `_parse_range` returns `(lo, 10**6)` for `2020-` and `(-10**6, hi)` for `-2024`, so cutting the end also handles open ranges. |
| `routers/cited.py` | `cited_filters` (line 65) takes `partial` and replaces the hand-built default at line 162 with `resolve_citing_years(parse_year_range(cy), partial=partial)`. |
| `warm.py` | `warm_pass` builds the default window as `f"{year - 3}-{year - 1}"` from the clock (search `year - 3`, line 233 at `22b1b26`). Use `last_complete_citing_year()`. Add the request the new Overview chart sends (`cited/oa-trend?axis=citing&rows=institute`, section 4) to the shared list of `_cited_requests`. |
| `services/cited/oa_trend.py` | `_first_last` (line 200) drops years above `last_complete_citing_year()`. In `_build`, drop publication years above it from `series` before `years` and the rows are built. |
| `services/cited/publishers.py` | `_growth` (line 479) drops years above `last_complete_citing_year()`. |
| `services/cited/age.py` | Line 394: `x_years = list(range(HEATMAP_FROM_YEAR, last + 1))` with `last` the greatest publication year in `cells_map`. |
| `services/cited/summary.py`, `schemas/cited.py` | `complete_max`. |

`partial` itself is not stored on `CitedFilters`. Only the resolved range is, so two requests with the same resolved range share one cache entry.

#### Frontend

| File | Change |
|---|---|
| `lib/api.ts` | `CitedSearchParams.partial?: boolean`. `citedParams` (line 1025) adds `partial: "true"` when set. Every cited request and `citedCsvHref` (line 1054) go through `citedSearch`, so all follow. |
| `components/cited/cited-params.ts` | `readCitedParams` reads `partial=1` into `filters.partial`, `writeCitedParams` writes it when true. New pure functions: `completeRange(range, completeMax, partial)` (the cap) and `defaultCitingWindow(tab, completeMax, today)` (replaces the clock-only version at line 121). |
| `app/[inst]/cited/page-client.tsx` | `completeMax = summary.data?.year_range.complete_max ?? currentYear - 1`. `fetchFilters` (lines 182 to 185) applies `completeRange`. The checkbox next to the window chip (lines 250 to 252) with the tick and clear rules. `windowLabel` (lines 209 to 213) uses the capped range and the suffix. `completeMax` is passed to the views that need it. The note at line 335 shows only when `partial` is set. |
| `components/cited/filters.tsx` | The citing-year range control writes `partial` with a range whose end is above `completeMax`, and removes it otherwise. The "to" placeholder (line 320) shows `completeMax` instead of "2026". The control is shared with the publication-year and age ranges, so the rule applies to the citing-year instance only. |
| `components/cited/trend-tab.tsx` | `partialLastX` (line 214) is true when the last year is above `completeMax`. |
| `components/cited/oa-view.tsx` | `lastCompleteYear` (lines 53 to 56) and the first-point pick (line 75) use the `completeMax` prop instead of the calendar. |
| `components/cited/units-view.tsx` | The note at line 285 shows when `provisional && partial`. |
| `messages/en/cited.json` | New `citingWindow.includePartial` and `citingWindow.partialSuffix`. `citingWindow.all` reads "Citing years: {range} (default: all complete years)". |

#### Tests

Backend, in a new `backend/tests/test_cited_complete_years.py` with the helpers of `test_cited_api.py` and `test_cited_oa_trend.py` (section 11):

1. Without parameters, a fact in `THIS_YEAR` is absent from the summary and a fact in `THIS_YEAR - 1` is present.
2. With `partial=true`, the fact in `THIS_YEAR` is present.
3. `cy=2020-{THIS_YEAR}` without `partial` counts up to `THIS_YEAR - 1`.
4. `cy={THIS_YEAR}` without `partial` selects nothing.
5. `JB_CITED_COMPLETE_THROUGH_YEAR={THIS_YEAR - 2}` lowers `complete_max` and the counted range (`monkeypatch.setenv`, then `reset_settings_cache()`).
6. A setting above `THIS_YEAR - 1` is ignored.
7. `year_range.complete_max` is in the summary, also for an empty selection.
8. With `partial=true`, the first and last averages of `/cited/oa-trend` still skip `THIS_YEAR`, and the published axis ends at `THIS_YEAR - 1`.
9. The heatmap `x_years` ends at the last publication year present.
10. The warm-up request list (the tests of `warm.py`) uses the pinned year when the setting is set.

Existing test to adjust: `test_oa_trend_first_last_exclude_current_year` (line 188) seeds a work in `THIS_YEAR` and passes `partial=true`. The full run shows any other test that relies on the current year being in the default range. `test_cited_oa_trend.py` is the only cited test file that seeds around `date.today()`.

Frontend, in `tests/cited-params.test.ts` and `tests/cited-range-control.test.tsx`: the `partial` round trip, `completeRange`, `defaultCitingWindow` with a pin and with `partial`, the typed-end rule, and the checkbox label with a span of incomplete years.

#### Documentation

`DEPLOYMENT.md` gets a row for `JB_CITED_COMPLETE_THROUGH_YEAR` in the table of cited harvest settings (lines 97 to 101). `docs/data-pipeline/cited-works.md`, entry "Default citing window" (line 34), gains the rule and the setting.

### 4. Request 2: open access per publisher, and on the Overview

#### Agreements table: API

`GET /cited/agreements` and `agreements.csv`: each row gains four fields, appended after `trend`.

| Field | Type | Content |
|---|---|---|
| `publisher_references` | int | All references in the selection to the row's publisher (`publisher_id`), in the selected unit. 0 when the row has no publisher. |
| `open_references` | int | Of those, the references whose OA status is an open group. |
| `open_share` | float or null | `open_references / publisher_references`, null when there are none. |
| `open_trend` | `CitedTrend` | Open share per citing year present in the selection. A year with fewer than `MIN_KNOWN` (30) references gets null. |

Open groups are the `OA_GROUPS` that are not in `filters.need` and not `unknown`. With the default `need=closed` these are gold, hybrid, diamond, bronze and green.

Several rows can serve one publisher. "Elsevier (UKB)" and "Springer (UKB)", "Nature Portfolio" and "Springer Lecture Notes in Computer Science" do. The four values are the same on each of those rows.

#### Agreements table: backend

| File | Change |
|---|---|
| `services/cited/filters.py` | `open_oa_condition(filters)` for the facts, and `rollup_open_oa_condition(filters)` for the rollup. |
| `services/cited/agreements.py` | A second `together` call after the first one in `agreements()` (line 217). The first call yields `top_pubs`, the publisher of each row. The second runs one grouped query for references and open references per `(top_publisher_id, citing_year)`, for the publishers on the rows. It reads the rollup when `can_use_rollup(filters, unit)` allows it and the facts otherwise, the split `oa_trend()` makes (line 272). |
| `schemas/cited.py` | The four fields on `CitedAgreementRow` (line 446). |

The CSV needs no code. `agreements_csv` takes its columns from `CitedAgreementRow.model_fields` and writes nested values as JSON.

#### Agreements table: frontend

`components/cited/agreements-view.tsx`:

- Two columns after "Trend". "Open access" shows `formatInt(open_references)` with the open share underneath in muted text. "Open trend" shows a `Sparkline` of `open_trend.values` and the change in percentage points from the first to the last non-null value.
- A row without a publisher shows an em dash in both columns.
- `colSpan` of the detail cell (line 116) becomes 11.
- The sort button inside the "Served" header (lines 199 to 212) becomes the shared sort button (section 6).
- Overflow fix (request 5). The agreement name now runs into the Kind column ("IEEE/IET Electronic Library (IEL)"). A `max-width` on a `td` does not constrain an automatic-layout table. The expand button gets `block max-w-56`, and rows without the button get their two spans in `div.max-w-56`. The "Publishing deal" link truncates the same way with `max-w-40`. The Kind cell gets `whitespace-nowrap`.
- Every header gets an explainer (section 6).

#### Overview: frontend

`components/cited/overview-view.tsx`:

- A card "All references" above "Read access by content kind", with one stacked bar. The parts are each open OA group, "Needs access with read access" and "Needs access without read access". Data: `totals.oa`, `totals.needs_access_covered`, `totals.needs_access_uncovered`. `OaBar` (`components/cited/shared.tsx`, line 78) gets an optional `needs` prop with those two counts. When it is set, the need groups are replaced by two parts in `READ_SPLIT_COLORS` with the labels of `useCitedReadLabels()`.
- A first card "Open access" with the number of open references and its share of all references.
- The "Covered by read access" card states its share of all references: "{share} of all references. Without read agreements these would not be readable."
- The "Read coverage per citing year" line (lines 244 to 273) is replaced by a 100% stacked area per citing year with the layers of the bar, unknown left out. Data: `/cited/oa-trend` with `axis=citing` and `rows=institute`, with the citing window cleared. That is the second request the view already makes (lines 114 to 117). The dashed tail marks a year above `completeMax`.
- The series code moves out of `oa-view.tsx` (lines 83 to 118) into `components/cited/oa-series.ts`. Both views call it (section 5).

#### Overview: backend

`access_by_year` leaves `CitedSummaryResponse` (line 134), `CitedAccessByYear` (line 126) and `_summary_rest` (the `by_year=True` query) once the overview no longer reads it. The overview chart is its only consumer. This is an API change, so the schema refresh follows. The removal belongs to slice 4, not slice 1: if slice 1 removed the field, the regenerated `api-types.ts` would break `overview-view.tsx` and the frontend build until slice 4 lands.

#### Tests

Backend, in `test_cited_v2.py` next to `test_agreements_served_counts` (line 215): a publisher with open and closed references in two citing years gives the right `publisher_references`, `open_references`, `open_share` and `open_trend`. A year under the floor gives null. A row without a publisher gives zeros and null. `need=closed|bronze|green` moves bronze and green out of the open count. Two rows of one publisher show the same values. The CSV carries the new columns. The removal of `access_by_year` needs no test of its own: the openapi drift check and the frontend build cover it.

Frontend: `tests/oa-series.test.ts` covers the series helper in both views' inputs. A render test of the overview cards checks the "of all references" sentences.

### 5. Request 3: age of what each citing year cites, and absolute numbers

#### Age view

`components/cited/age-tab.tsx` gets a section between the overall stats (lines 191 to 210) and the histogram (lines 212 to 289), titled "What each citing year cites". It holds three charts:

1. The heatmap. `components/charts/heatmap.tsx` exists and is unused. Rows are citing years (`yLabels`), columns are publication years of the cited work (`xLabels`), a cell is the number of references (`values[row][column]`). `xTickStep` 5 keeps the labels readable. It is already keyboard reachable.
2. The age mix. `components/charts/histogram.tsx` with one `HistogramBar` per citing year (`label`) and the age groups as `parts`, from "0 to 1" at the bottom to "21 or more" at the top. Values are shares in percent, so every bar is as tall as the next and the parts show the spread. Up to 16 bars show every year label.
3. The median age per citing year as a single-line `LineChart`.

A pure helper, `components/cited/age-mix.ts`, turns the heatmap into rows of `{ citingYear, total, median, shares }`:

- Age is citing year minus publication year of the cell.
- `earlier[y]` counts references published before the first column. They belong to the oldest group. That is exact when `y - x_years[0] + 1 >= 21`, which holds for every citing year from 2010 with columns from 1990.
- Negative ages (cited work published after the citing work) form an "under 0" part when present, as the histogram already does.
- The median is the first age where the cumulative count reaches half of the row.
- References without a publication year are not in the heatmap. The caption says so.

Colours for the age groups use one hue in six steps, next to `citedOaColor` in `components/cited/shared.tsx`.

#### Open access tab

`components/cited/oa-view.tsx`:

- A switch "Share of references / Number of references" beside the axis select, in the URL as `oaMode`. `share` is the default and is not written. `leaveView` in `page-client.tsx` clears it like `oaAxis`.
- The switch is a `SwitchGroup` extracted from the unit switch in `components/cited/summary-header.tsx` (lines 88 to 111). The unit switch uses it too, so the page has one switch.
- `components/cited/oa-series.ts` exports `oaStackSeries(points, { labels, readLabels, need, mode })`. Share mode divides by `known`, as the view does today. Count mode passes the absolute counts and adds an "Unknown" layer, so the stack equals all references of the year. Count mode sets `formatValue` to `formatInt` and the axis label to "References".
- The cards stay shares.
- On the published axis, one line points to Explore, view "Age". Researchers cite recent work most.

`LineChart` stacks raw values and scales to the per-year total, so count mode needs no chart change.

#### Tests

`tests/age-mix.test.ts` for the helper (buckets, `earlier`, negative ages, median). `tests/oa-series.test.ts` for both modes. `tests/cited-params.test.ts` for `oaMode`. The chart tests under `tests/charts/` stay as they are.

### 6. Request 4: explainers for the whole app

#### Mechanism

| Feature | Support on 2026-12-09 |
|---|---|
| `popover="hint"` | Chrome and Edge 151, Firefox 153 (July 2026). Not in Safari. |
| `interestfor` | Chrome and Edge 149 (June 2026). Not in Firefox or Safari. |
| Popover API (`popover="manual"`) | Baseline since 2023, every browser. |
| CSS anchor positioning | Baseline 2026, available since January 2026. |

The platform-native route from the modern-web-guidance skill needs the `interestfor` polyfill (Firefox and Safari), a `beforetoggle` shim for Safari where `hint` falls back to `manual`, and a script that wires the ARIA attributes. The harness browser is Chromium 150 with all of it native, so the polyfilled paths cannot be checked on this host.

The decision is one component, for four reasons:

- `popover="manual"` with `showPopover()` puts the hint in the top layer, so table wrappers with `overflow-x-auto` and cards cannot clip it.
- Hover, focus, long-press, Escape and "one hint at a time" live in the component. That is one code path for every browser, and it can be tested in jsdom and in the harness browser.
- No dependency and no polyfill.
- The props are the contract. When `interestfor` is available everywhere, the internals can switch to it without touching a call site.

When `interestfor` is available in every browser, the internals can move to it. The components, the migration list and the tests in this section stay the same.

#### Components

New `frontend/components/ui/hint.tsx`:

| Export | Purpose |
|---|---|
| `Hint` | Shows `content` on hover, focus and long-press. Props: `content` (text), `side` (`top`, the default, or `bottom`), `className`, `children`. |
| `InfoTip` | A toggletip for longer text and text with a link. A small button with the info icon and `aria-label="More about {label}"` that opens on click, Enter, hover and focus. Props: `label`, `content`. |
| `placeHint` | A pure function. It returns the position for an anchor rectangle, a hint size and a viewport: below the anchor, above it when the space below is too small, and kept inside the viewport with an 8 px margin. |

Rules:

- `children` of `Hint` is one element. When it is focusable (button, link, input, select, or an element with `tabIndex`), `Hint` clones it and adds the handlers and `aria-describedby`. Otherwise `Hint` wraps it in a `span` with `tabIndex={0}` and a dotted underline.
- The hint opens after a hover delay of about 150 ms and at once on keyboard focus. Moving the pointer from the trigger onto the hint keeps it open.
- It closes on Escape, when the pointer leaves both, when focus leaves, and when another hint opens. Nothing moves focus into the hint.
- While open, it repositions on scroll and resize. It is positioned with `getBoundingClientRect()` of the trigger and `position: fixed`.
- An `InfoTip` also closes on a pointer press outside and keeps `aria-expanded` in step.
- The hint has `role="tooltip"`. The trigger gets `aria-describedby` while it is open.
- Panel classes reuse the chart readout: `rounded-[var(--radius)] border border-[var(--border)] bg-[var(--card)] px-3 py-2 text-xs leading-relaxed text-[var(--foreground)] shadow-md`, with `max-w-xs max-h-[60vh] overflow-y-auto`.
- Every trigger shows that it has more to tell: a dotted underline on a `Hint` trigger, the info icon on an `InfoTip`. Icons come from `lucide-react`, the one icon set the app uses.
- The one generic string lives in `messages/en/common.json` (`moreAbout`), because `SectionMessages` loads `common` for every section.

Check in the harness browser that a hint inside a `Table` wrapper with `overflow-x-auto` and inside a card with a hover transform is not clipped or offset. If a transformed ancestor offsets it, render the panel through a fixed-position portal at `document.body`.

New `frontend/components/ui/sort-head.tsx`, the shared sort button:

- Props: `label`, `hint`, `direction` (`asc`, `desc` or null), `onClick`, `className`.
- It renders the button with the label and the icon. The icon is `size-3`: `ChevronsUpDown` at 50% when unsorted, `ArrowUp` or `ArrowDown` in the primary colour when sorted.
- The button sits in a `Hint`. The content is the caller's `hint` followed by the sort-state sentence from `common.json` `sortHead.*`, as the journals table joins them today. No native `title`.
- The `th` stays with the caller, so the cited views keep their `aria-sort` on `TableHead`.
- `components/search/sort-head.tsx` becomes a short adapter: the same props as today (`columnId`, `label`, `state`, and `title` renamed to `hint`) that computes `direction` from `state` and renders the shared button. Its 21 usages in `app/[inst]/author/page-client.tsx`, `funders/page-client.tsx`, `orgunit/page-client.tsx`, `publisher/page-client.tsx` and `components/search/journals-landing.tsx` stay as they are, apart from five `title=` arguments in `journals-landing.tsx` (lines 376, 393, 415, 428 and 441) that become `hint=`.
- The four local copies in the cited views (`citing-tab.tsx` 76 to 126, `journals-tab.tsx` 75 to 124, `works-tab.tsx` 47 to 96, `publisher-table.tsx` 64 to 102) are deleted. Their call sites import the shared button.

`TableHead` in `components/ui/table.tsx` (line 35) gains `hint`. With it, the label sits in a `Hint`.

#### Migration

| What | Count | Change |
|---|---|---|
| Native `title` explainers | 86 in 34 files (appendix A) | `Hint`, `InfoTip` or the `hint` prop. Two are inline literals: `cited/marco/marco-page.tsx` line 179 (Dutch) and `cited/publisher-table.tsx` line 378. Both become message keys. |
| `SourceNote` (`components/source-note.tsx`) | 49 usages in 21 files | Its props stay. Its CSS panel becomes the shared panel inside an `InfoTip`, so the 49 call sites do not change. |
| KPI tiles that take a `hint` prop | `detail-kpi-strip.tsx`, `detail-summary.tsx`, `journal/shared.tsx` line 62, `journal/openaire-card.tsx` line 115 | The tile renders a `Hint`. Callers do not change. |
| Sort headers | 5 journals files, 4 cited views | The shared button (above). |

The other 114 native `title` attributes stay. They name an icon-only control (56), label a chart element (10) or echo a truncated value (48).

Guard against new debt:

- `frontend/eslint.config.mjs` gets two `no-restricted-syntax` selectors under the existing `rules`. One rejects a `title` attribute on an element that also has `tabIndex`. The other rejects a `title` on `th` and `TableHead`. These are the two shapes an explainer takes. On the current tree they match one file (`components/journal/shared.tsx`) and ten header cells, all in the migration list, so the rule is clean when slice 7 ends. A remaining legitimate match narrows the selector.
- The "Conventions" section of `AGENTS.md` gets one line: "Explainers use `<Hint>`, `<InfoTip>` or the `hint` prop of `TableHead` and `SortHead`. A native `title` names an icon-only control, a chart element or a truncated value."

#### Explainer texts for the cited dashboard

128 header cells in 11 files: `citing-tab` 20, `marco-page` 18, `publisher-table` 12, `units-view` 13, `cocitation-tab` 11, `works-tab` 11, `agreements-view` 10, `gaps-view` 10, `age-tab` 8, `journals-tab` 8, `oa-view` 7. Besides those: the cards, the badges, the sparklines and the switches.

Each text answers "what does this count" in one or two sentences and names the denominator. Keys live beside the label key of the element, named `<key>Hint`. The order of work is columns first, then cards and badges, then the charts' captions where a caption repeats a label.

#### Tests

`tests/hint.test.tsx`: open on hover after the delay, at once on focus, close on leave, on Escape and on blur, one open at a time, pointer travel onto the hint keeps it open, `InfoTip` toggles and keeps `aria-expanded` in step, an outside press closes it, `placeHint` flips and clamps. jsdom has no `showPopover`, so the test stubs it. `tests/ui-sort-head.test.tsx`: the icon for each `direction` and the hint. The existing `i18n-keys` and `i18n-namespaces` tests check the new keys.

### 7. Request 5: styling

| Change | Where |
|---|---|
| Remove `uppercase tracking-wide` from `TableHead` | `components/ui/table.tsx` (lines 35 to 41) |
| Sentence case and 12 px semibold for the filter group headings "UT PUBLICATIONS (CITING)" and "CITED LITERATURE" | `components/cited/filters.tsx` (lines 579 and 594) |
| Sentence case for the "IMPRINTS" sub-heading | `components/cited/publisher-table.tsx` (line 420) |
| Sort icons as in the journals table (`size-3`) | the shared sort button (section 6) |
| Cited selects and inputs take the journals toolbar size, 36 px high and 14 px text, with the 44 px touch size below 960 px | `selectClass` in `components/cited/shared.tsx` (line 240, now 32 px and 12 px, documented as matching the collaborations page) and the range inputs in `filters.tsx` (line 299, now 32 px and 12 px) |

The `TableHead` change reaches 24 files outside the cited dashboard (admin tables, publisher, author and org unit pages). They show caps for the same reason and change with it.

Not aligned on purpose: row density and right-aligned numbers. Cited tables have 10 to 18 columns, the journals table has 7.

### 8. Work slices and order

| Slice | Scope | Owns |
|---|---|---|
| 0 | Step 0 | nothing |
| 1, backend | Sections 3 and 4 (API parts, without the `access_by_year` removal), then the schema refresh | `backend/` files of those sections, `backend/tests/`, `docs/data-pipeline/cited-works.md`, `openapi.json`, `frontend/lib/api-types.ts`. The `DEPLOYMENT.md` row goes to whoever owns that file in the same wave. |
| 2, hint component | Section 6 (components), the `TableHead` row and the sort-icon row of section 7 | `components/ui/hint.tsx`, `components/ui/sort-head.tsx`, `components/ui/table.tsx` (the `hint` prop and the removal of `uppercase tracking-wide`), `components/search/sort-head.tsx`, the five `hint=` arguments in `journals-landing.tsx`, `messages/en/common.json`, `tests/hint.test.tsx`, `tests/ui-sort-head.test.tsx` |
| 3, frontend request 1 | Section 3 | `lib/api.ts`, `cited-params.ts`, `use-cited-params.ts`, `page-client.tsx`, `filters.tsx`, `trend-tab.tsx`, `oa-view.tsx`, `units-view.tsx`, `cited.json` |
| 4, frontend request 2 | Section 4, including the `access_by_year` removal in the backend and a second schema refresh | `agreements-view.tsx`, `overview-view.tsx`, `oa-series.ts`, `shared.tsx` (`OaBar`), `cited.json`, `schemas/cited.py`, `services/cited/summary.py`, `openapi.json`, `lib/api-types.ts` |
| 5, frontend request 3 | Section 5 | `age-tab.tsx`, `age-mix.ts`, `oa-view.tsx`, `summary-header.tsx`, `shared.tsx` (`SwitchGroup`), `cited-params.ts`, `page-client.tsx` (`leaveView`), `cited.json` |
| 6, cited tables | Section 6 (shared sort button in the four views, explainer texts for cited) and the cited rows of section 7 | `components/cited/**` not named above, `cited.json`, `citedUnits.json` |
| 7, app-wide migration | Section 6, migration table | the 26 files of appendix A outside `components/cited/**`, `components/source-note.tsx`, `detail-kpi-strip.tsx`, `detail-summary.tsx`, `AGENTS.md`, the message files of those pages. The `eslint.config.mjs` guard is added in slice 8, because it also matches header cells in `components/cited/**` that slice 6 migrates. |
| 8, finish | Sections 9 and 10 | docs, deploy |

Order and parallels:

1. Slice 1 and slice 2 run in parallel. They share no file. Slice 1 ends with the schema refresh: `cd backend && uv run python scripts/dump_openapi.py && cd ../frontend && npm run generate`.
2. Slices 3, 4, 5 and 6 run one after another, or go to one agent. They all edit `cited.json`, and 3, 4 and 5 all edit `shared.tsx` or `page-client.tsx`.
3. Slice 7 runs in parallel with slices 3 to 6. It starts after slice 2, which renames the sort-header prop. Its files do not overlap with slices 3 to 6, so it can share the working tree.
4. Slice 8 adds the ESLint guard, runs the full gates and integrates with one conventional commit per slice.
5. `DEPLOYMENT.md` is also edited by the web-sources plan. When both run in one session, one agent owns the file at a time (see the implementation plan).

The hint component (slice 2) is self-contained and suits a subagent. Its brief is the "Mechanism", "Components" and "Tests" parts of section 6 plus the sort-icon row of section 7.

### 9. Verification and delivery

Per slice, the commands of step 0 that cover the changed area, plus:

- Backend: regenerate `openapi.json` and confirm no diff.
- Frontend: `npm run test`, `npm run lint`, `npm run format:check`, `npm run lint:cycles`, `npm run build`.
- UI on the test stack (`compose.test.yml`: frontend 3201, backend 8201, db 5533), checked in a browser:
  - the header checkbox off, on, and after a tick and a clear, with the citing-window label in each state
  - a pasted `cy` above `complete_max` without `partial`, capped, and the same link with `partial=1`
  - the year control in the site header ending in the current year: capped without `partial`, used as given with it
  - the Agreements table with the two new columns and no overflow in the name column
  - the Overview with the "All references" bar, the cards and the stacked per-year chart
  - the Open access tab in share mode and count mode, on both axes
  - the Age view with the heatmap, the age mix and the median line
  - a hint on hover and on keyboard focus, dismissed with Escape; a toggletip by click
  - table headers in sentence case on the journals page, two cited tables and one admin table
- Numbers after the deploy, against section 10.

Then `./deploy.sh`, `docker compose ps`, and a look at the public site.

### 10. Live values to check against

Measured on 2026-12-09 for institution `ut`. "API" is the live backend with default filters. "SQL" is `cited_reference_facts` without the metadata-completeness filter, so SQL counts are higher than API counts.

| What | Value | Source |
|---|---|---|
| Facts | 2,299,822 rows, citing years 2010 to 2026 | SQL |
| Citing year 2026 | 2,165 citing works with 123,348 references, against 3,530 works in 2025 | SQL |
| Open share by citing year | 25.8% (2010), 58.0% (2025), 59.4% (2026) | SQL |
| Open share by publication year of the cited work | 40.8% (2010), 70.9% (2020), 80.2% (2024), 81.3% (2025), 84.6% (2026) | SQL |
| References published in 2025 | 10,318 with citing year 2026, 3,271 without, 84.3% open | SQL |
| Age mix, citing years 2010 to 2025 | Flat over time. Median 7 to 8 years, lower quartile 4, upper quartile 13 to 14. Ages 0 to 5 take 36 to 40%, 6 to 10 take 25 to 27%, 11 to 20 take 21 to 25%, older take 11 to 13%. | SQL |
| Summary, citing years 2023 to 2025 | `year_range` is `{min: 2010, max: 2026}`. 244,075 references need access (45.1% of all), 192,519 of those have read access (78.9%, 35.6% of all), 51,556 do not. | API |
| `access_by_year`, citing years 2023 to 2025 | 2023: 85,485 need access, 67,428 covered. 2024: 79,238 and 62,317. 2025: 79,352 and 62,774. | API |
| Elsevier BV (`P4310320990`), citing years 2023 to 2025 | 125,294 references, 60,523 open (48.3%) | API, publishers |
| Springer Nature (`P4310319965`), citing years 2023 to 2025 | 74,398 references, 42,716 open (57.4%) | API, publishers |
| Agreements | 53 rows. "Elsevier (UKB)": 113,551 references, 59,988 needs-access served. "Springer (UKB)": 34,075 and 16,679. | API |

After request 1 the default summary reports `complete_max: 2025`, and `/cited/oa-trend?axis=citing` ends at 2025 unless `partial=true`. After request 2 the Elsevier row shows `publisher_references` 125,294 and `open_references` 60,523, and every Springer Nature row shows 74,398 and 42,716.

### 11. Code map

Backend, under `backend/src/journal_browser/`:

- `routers/cited.py`: `cited_filters` (line 65) builds `CitedFilters` for every `/cited` route. `UnitDep` (line 45), `FiltersDep` (line 188).
- `services/cited/filters.py`: `OA_GROUPS` (21), `NEED_GROUPS` (24), `parse_year_range` (51), `CitedFilters` (94), `conditions` (189), `need_condition` (267), `uncovered_need_condition` (272), `covered_need_condition` (277), `can_use_rollup` (282), `rollup_conditions` (296), `rollup_need_condition`, `rollup_uncovered_need_condition`, `rollup_covered_need_condition`, `unit_count(unit, cond)` (391), `oa_split_counts` (415). `unit_count` counts rows for `references`, distinct cited works for `cited`, distinct citing works for `citing`.
- `services/cited/oa_trend.py`: `_facts_year_counts` (61), `_rollup_year_counts` (78), `_first_last` (189), `oa_trend` (257), `MIN_KNOWN = 30` (44), `PUBLISHED_FROM = 1990` (48).
- `services/cited/agreements.py`: `agreements()` (217) runs seven queries in one `together` call and returns one `CitedAgreementRow` per current read agreement. `publisher_id` is the publisher the agreement serves most (`_publisher_by_deal`). `agreements_csv` (195).
- `services/cited/age.py`: `_build_age_base` (209) returns `cells_map` (citing year, then publication year) and `earlier_map`. `age()` (329) builds the heatmap at lines 393 to 480.
- `services/cited/summary.py`: `_summary_rest` builds `year_range` (405) and `access_by_year` (408). `summary()` (438).
- `services/cited/common.py`: `_cells` (175) writes dict and list values as JSON, `_raw_csv` (747).
- Cache pattern: `epoch = await cache_epoch(session)`, `key = (name, institution.id, filters, ..., epoch)`, `return await cache_build(FACET_CACHE, key, SNAPSHOT_TTL, _build)`.
- Settings: env prefix `JB_`. `settings_schema.py` lists only `enable_cited_works`, so the new setting is an environment variable with a row in `DEPLOYMENT.md`.
- Tests: `backend/tests/test_cited_api.py` has `_cited` (47), `_rebuild_rollup` (63), `_fact` (71) and the `cited_api` fixture (99, citing years 2021 and 2022). `test_cited_oa_trend.py` has `THIS_YEAR` (30), `_add_work` (37), `_refs_for_work` (54), `_get` (65). `test_cited_v2.py` builds `ReadDeal` and `ReadDealRule` inline. Tests use the real clock and `monkeypatch.setenv` with `reset_settings_cache()`.

Frontend, under `frontend/`:

- `app/[inst]/cited/page-client.tsx`: the year control of the site header (lines 176 and 180, `useYearRange`), `fetchFilters` (182 to 185), `windowLabel` (209 to 213), `leaveView` (221), the header (245 to 263), the tab branches (301 to 383).
- `components/cited/cited-params.ts`: `CitedParams` (22), `defaultCitingWindow` (121), `readCitedParams` (139), `writeCitedParams` (262), `hasActiveCitedFilters` (297).
- `lib/api.ts`: `CitedSearchParams`, `citedParams` (1025), `citedSearch` (1042), `citedCsvHref` (1054). The cited hooks are in `hooks/use-api.ts`.
- `components/cited/overview-view.tsx`: cards 171 to 206, kind bars 209 to 242, per-year chart 244 to 273, the second summary call 114 to 117.
- `components/cited/oa-view.tsx`: `lastCompleteYear` 53 to 56, the series 83 to 118, the cards 170 to 214, the chart 223 to 230.
- `components/cited/agreements-view.tsx`: nine `TableHead` columns, the detail cell with `colSpan` (116), the inline sort button (199 to 212).
- `components/cited/age-tab.tsx`: overall stats 191 to 210, histogram 212 to 289, publisher table 291 to 418.
- `components/cited/summary-header.tsx`: the unit switch (88 to 111).
- `components/cited/shared.tsx`: `CITED_OA_GROUPS` (19), `citedOaColor` (42), `useCitedOaLabels` (47), `oaParts` (67), `OaBar` (78), `pct` (108), `OaLegend` (116), `fmtOne` (137), `fmtGrowthPp` (144), `needGroups` (154), `selectClass` (240), `READ_SPLIT_COLORS` (289), `useCitedReadLabels` (297).
- `components/charts/`: `line-chart.tsx` (`stacked`, `partialLastX`, `xTickStep`, `height`, `yLabel`, `formatValue`, `ariaLabel`), `histogram.tsx` (`HistogramBar` is `{ label, parts: [{ id, label?, color, value }] }`, 176 px high), `heatmap.tsx` (`xLabels`, `yLabels`, `values`, `xName`, `yName`, `formatValue`, `cellLabel`, `xTickStep`), `sparkline.tsx`.
- `components/source-note.tsx`: a CSS hover panel (`group-hover:block`), root `span` with `tabIndex={0}`, 49 usages.
- `components/search/sort-head.tsx`: 57 lines, `columnId`, `label`, `state`, `title`. Imports `COLUMN_SORTS` from `lib/search-config`.
- `app/providers.tsx`: `QueryClientProvider`, `YearFilterProvider`, `UsageTracker`. The mount point for anything global on the client.
- Tests: vitest with jsdom and no setup file. Each test imports `@testing-library/jest-dom/vitest` and wraps the render in `NextIntlClientProvider` with the real message JSON. Existing: `tests/cited-params.test.ts`, `tests/cited-range-control.test.tsx`, `tests/cited-shared.test.ts`, `tests/charts/*`, `tests/i18n-keys.test.ts`, `tests/i18n-namespaces.test.ts`.

### Appendix A: the 86 native explainers

Count and text source per file, under `frontend/`. The class count of the inventory is 86 (28 under `app/`, 58 under `components/`). The itemised list below adds up to 85, so one explainer is missing from it. Before slice 7 starts, grep `title=` in these files and add what the list misses.

`app/` (28 in 8 files):

| File | Count | Text source |
|---|---|---|
| `app/[inst]/journals/[issn_l]/page.tsx` | 16 | `journals.json`: `header.doajHint`, `header.issnLHint`, `apc.yearColHint`, `apc.countColHint`, `apc.zeroColHint`, `apc.meanColHint`, `apc.rangeColHint`, `similar.publicationsHint`, `similar.similarityTitle`, `metrics.*Hint` (six) |
| `app/[inst]/deals/page-client.tsx` | 4 | `deals.json`: `condition.applies`, `card.archiveBadgeTitle`, `card.currentBadgeTitle`, `card.noCostDataTitle` |
| `app/[inst]/orgunit/page-client.tsx` | 2 | `orgunits.json`: `tooltips.dealWorks`, `tooltips.apc` |
| `app/[inst]/publisher/page-client.tsx` | 2 | `publishers.json`: `quartileChipHint`, `apcCoverage` |
| `app/[inst]/author/[authorId]/page.tsx` | 1 | `authors.json`: `detail.matchScoreTitle` |
| `app/[inst]/collaborations/page-client.tsx` | 1 | `collaborations.json`: `modes.rollupHint` |
| `app/[inst]/docs/[slug]/page-client.tsx` | 1 | `docs.json`: `doc.editedTitle` |
| `app/[inst]/orgunit/[...slug]/page.tsx` | 1 | `orgunits.json`: `detail.authors.shareHeaderTitle` |

`components/` (45 in 18 files outside the cited dashboard):

| File | Count | Text source |
|---|---|---|
| `journal/publications-card.tsx` | 6 | `journals.json`: `publications.pureOnlyHint`, `citationsTitle`, `fwciTitle`, `usageTitle`, `licenseHint`, `retractedHint` |
| `search/journals-landing.tsx` | 6 | `home.json`: `table.pubTypeTooltip`, `table.doajTooltip`, `table.licenseTooltip`, `table.citednessCellTitle`, `search.semanticTitle`, `toolbar.sortTitle` |
| `shortlist/shortlist-table.tsx` | 6 | `home.json`: `table.apcTooltip`, `table.worksTitle`, `table.listPriceTitle`. `shortlist.json`: `cells.unavailableTitle`. `common.json`: `facets.titleDoajYes`, `facets.titleDoajNo`. One green-route string. |
| `apc-text.tsx` | 4 | `common.json`: `apc.listTitle`, `listConvertedTitle`, `listNoRateTitle`, `paidTitle`, `paidTitleNoCount`, `paidDetail` |
| `badges.tsx` | 4 | `common.json`: `badges.*Title` |
| `filter-panel.tsx` | 4 | `common.json`: `facets.groupHint`, `facets.optionCountTitle`, `facets.countPending`, `facetTitle` |
| `funder/funder-picker.tsx` | 2 | `common.json`: `funder.selectedTitle`, `funder.worksTitle` |
| `oa-trend.tsx` | 2 | `common.json`: `trend.yearInProgress`, `trend.bronzeNote` |
| `admin/identities-table.tsx` | 2 | `admin.json`: `identities.statusFilterTitle`, `identities.orcidBadgeTitle` |
| `detail-kpi-strip.tsx` | 1 | prop `item.hint` |
| `detail-summary.tsx` | 1 | prop `item.hint` |
| `journal/deal-panel.tsx` | 1 | `journals.json`: `deal.correspondingOnlyHint` |
| `journal/green-oa-panel.tsx` | 1 | `journals.json`: `greenOa.feeHint` |
| `journal/openaire-card.tsx` | 1 | prop `item.hint` |
| `journal/shared.tsx` | 1 | prop `hint` on the KPI tile |
| `gap-entries.tsx` | 1 | `authors.json`: `detail.oaOnlyTitle` |
| `admin/runs-table.tsx` | 1 | `admin.json`: `runs.supersededTitle` |
| `admin/work-identities-table.tsx` | 1 | `admin.json`: `workIdentities.statusFilterTitle` |

`components/cited/` (12 in 8 files):

| File | Count | Text source |
|---|---|---|
| `cited/journals-tab.tsx` | 3 | `cited.json`: `tabs.journals.relShareTitle`, `tabs.journals.readTitle` |
| `cited/publisher-table.tsx` | 3 | `cited.json`: `publishers.columns.readTitle`, `publishers.columns.growthTitle`. One inline string (line 378). |
| `cited/cocitation-tab.tsx` | 1 | `cited.json`: `tabs.cocitation.readBadgeTitle` |
| `cited/filters.tsx` | 1 | `cited.json`: `need.hint` |
| `cited/gaps-view.tsx` | 1 | `cited.json`: `tabs.gaps.readHasTitle` |
| `cited/marco/marco-page.tsx` | 1 | inline Dutch literal (line 179) |
| `cited/units-view.tsx` | 1 | `citedUnits.json`: `journals.relativeHint` |
| `cited/works-tab.tsx` | 1 | `cited.json`: `tabs.works.fetchedHint` |

## Addendum (2026-12-09): the export size cap

The workbook is shared by mail and chat, and one of several hundred MB fails to open on most machines. The default citing window (2010 to 2026) holds 2,297,611 references for UT. The workbook the warm pass built for five citing years came to 195 MB, and the CSV for the default window to 1.16 GB.

### Decision

- `EXPORT_MAX_REFERENCES = 750_000` in `services/cited/references.py` caps the workbook and the CSV alike. That is about four recent citing years for UT (540,824 references for 2023 to 2025).
- `_refuse_oversized` counts the selection with one query and raises `ExportTooLarge`. It runs before the export cache is read, so a file kept for a larger selection is never sent. A warm count takes 230 ms on the live database and a cold one 4.5 s.
- `GET references.csv`, `GET references.xlsx` and `POST references.xlsx` answer 413 with `{message, count, limit}` (`CitedExportTooLarge`). The download section of the Citing works tab words its message with the two counts. Its CSV button now fetches the file like the workbook button, so both can show the message. The links on the Marco page keep fixed selections that stay under the cap.
- The writer stores repeated text in the shared-string table (`xl/sharedStrings.xml`), keeps text that occurs once inline, and leaves empty cells out, because a spreadsheet counts a cell that holds an empty text as filled. The repeated text is journal names, ISSNs, deal names and read agreements. The workbook for three citing years (540,824 references) is 101.0 MB and builds in about 40 s. Four citing years (714,655 references) give 132.9 MB in about 45 s. The build raises the memory of the process from 96 MiB to a high-water mark of 190 MiB.

### Ruled out

- A cap in bytes: the size is known only after the build, so a refused download would still cost the visitor a minute.
