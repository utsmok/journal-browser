# Cited Literature Dashboard Overhaul: Implementation Plan

Status: Approved anchor plan (2026-12-03), superseding ad-hoc fixes against [cited-works-dashboard.md](cited-works-dashboard.md). The database and performance items shipped (migration `0025`, the rollup, SSR seeding); cited-works-v2.md (2026-12-04) later replaced the dimension-tab layout with per-question views.
Based on the live audit of `https://journalbrowser.samuelmok.cc/ut/cited` (`1,173,782` reference facts across `21,978` UT works 2020 to 2026, `760,232` cited works, backfill 100% complete).

## Goals & Scope

Implement all 14 recommendations from the live review across four areas:

1. **P0, fix live bugs and wrong numbers:** `unit=authors` external-author inflation, non-additive unit corruption, Scenario arithmetic & false copy, active-filter chip bugs (`clean=false`, `need`, `level`), flat spreadsheet-usable CSVs, and `Unknown publisher` visibility + publisher count consistency.
2. **P1, answer the core question and clarify terminology:** surface the true **Uncovered gap** (`closed` & not in a current deal) in KPIs, tables, and default sort; anchor the citing → references → cited mental model; fix Top Nav Year Filter behavior on `/cited`; reorganize and format the filter sidebar into Citing vs. Cited groups with OA color swatches.
3. **P2, upgrade visualizations, tables and workflows:** shared `OaLegend`, streamlined 8-column Publishers table + direct Publisher Drawer rendering `trend` and `faculties`, honest **Journals & sources** tab with source-type pills, cleaner Trend tab (Top 5 default, non-OA palette, interactive legend, in-tab publisher picker, max 3-year smoothing), Age tab (top overall cards, instant client-side threshold slider, `<0` bucket, 5-year heatmap ticks, sortable publisher table), Works tab (title/DOI search, `In deal` badge, `cited_by` sort, unit-independent), and Scenario tab (exact uncovered math, top-15 quick-picks, actual picked marker on Pareto).
4. **P3, hit <500 ms uncached performance:** add `cited_reference_rollup` table (Alembic `0025`, auto-backfilled in `upgrade()` and rebuilt in `harvest/cited_works.py:project`), page-first enrichment for `journals` and `publishers`, parallelized `trend.py`, split threshold cache in `age.py`, compact `/cited/scenario` endpoint, and SSR seeding in `app/[inst]/cited/page.tsx`.

---

## 1. Database & Rollup Architecture

### 1.1 Table `cited_reference_rollup`

Measured live cardinality on UT's `1,173,782` facts:
- Full rollup including `source_id` + `age_bucket` = `887,227` rows (only 1.3x reduction, rejected).
- Publisher/facet-level rollup without `source_id` / `publication_year` / `age_years` = **`242,640` rows (~5x compression)**, narrow row width, no `pure_uuid` or `cited_w_id`.

Create model `CitedReferenceRollup` in `backend/src/journal_browser/models/cited.py` (exported from `models/__init__.py`):

| Column | Type | Nullable | Notes |
|---|---|---:|---|
| `id` | `BigInteger` (PK, autoincrement) | no | Surrogate PK avoids NULL PK issues on nullable dimensions |
| `institution_id` | `Integer` FK `institutions.id` ON DELETE CASCADE | no | |
| `citing_year` | `SmallInteger` | no | |
| `citing_work_type` | `Text` | yes | Raw Pure type (normalized via `work_type_normalized` in queries) |
| `top_publisher_id` | `Text` | yes | `NO_PUBLISHER_ID` or P-id or `NULL` |
| `top_publisher_name` | `Text` | yes | |
| `host_org_id` | `Text` | yes | Imprint / source id for `no-publisher` |
| `host_org_name` | `Text` | yes | |
| `source_type` | `Text` | yes | |
| `work_type` | `Text` | yes | |
| `oa_status` | `Text` | yes | |
| `best_oa_license` | `Text` | yes | |
| `field` | `Text` | yes | |
| `deal_id` | `Integer` FK `deals.id` | yes | |
| `language` | `Text` | yes | |
| `is_retracted` | `Boolean` | no | server_default `false` |
| `is_paratext` | `Boolean` | no | server_default `false` |
| `cited_is_own` | `Boolean` | no | server_default `false` |
| `ref_count` | `Integer` | no | `COUNT(*)` of facts in group |

Indexes:
- `ix_cited_reference_rollup_inst_year` on `(institution_id, citing_year)`
- `ix_cited_reference_rollup_inst_pub` on `(institution_id, top_publisher_id)`

### 1.2 Alembic Migration `0025_cited_reference_rollup`

- File: `backend/alembic/versions/0025_cited_reference_rollup.py`
- `revision = "0025_cited_reference_rollup"`
- `down_revision = "0024_cache_store"`
- `upgrade()`:
  1. `op.create_table("cited_reference_rollup", ...)` + both indexes.
  2. Populate immediately from `cited_reference_facts` via `op.execute(...)` (`INSERT INTO cited_reference_rollup (...) SELECT ..., COUNT(*)::integer FROM cited_reference_facts GROUP BY ...`) so `./deploy.sh` (`bootstrap`) and test DBs get a populated rollup automatically.
- `downgrade()`: drop indexes and drop `cited_reference_rollup`. Must be tested reversible with `alembic downgrade -1 && alembic upgrade head`.

### 1.3 Harvest `project()` Rebuild

In `backend/src/journal_browser/harvest/cited_works.py`:
- Add `_PROJECT_ROLLUP_SQL` rebuilding `cited_reference_rollup` for `institution_id = :iid` from `cited_reference_facts`.
- Inside `project(session, institution)`: after rebuilding `cited_reference_facts`, run `DELETE FROM cited_reference_rollup WHERE institution_id = :iid` and execute `_PROJECT_ROLLUP_SQL` in the same transaction before `bump_cache_epoch(session)` and `session.commit()`. Return `{"facts": facts, "rollup": rollup}`.

### 1.4 Rollup Eligibility Helper

In `backend/src/journal_browser/services/cited/filters.py`:
```python
def can_use_rollup(filters: CitedFilters, unit: str, *, drop: str | None = None) -> bool:
    """True when the query can aggregate over cited_reference_rollup (sum(ref_count))
    instead of scanning cited_reference_facts."""
    if unit != "references":
        return False
    if filters.units and drop != "units":
        return False
    if filters.sources and drop != "src":
        return False
    if filters.pub_years and drop != "py":
        return False
    if filters.ages and drop != "age":
        return False
    return True
```
Provide `rollup_conditions(institution, filters, drop=None)`, `rollup_need_condition(filters)`, `rollup_count(cond=None)` (`func.coalesce(func.sum(_R.ref_count).filter(cond), 0)`), and `rollup_oa_split_counts()` mirroring `conditions()` / `unit_count()`.

---

## 2. Backend Fixes, API Contract & Performance

All routes live under `/api/v1/{inst}/cited`. After backend changes land, run:
```bash
cd backend && JB_SKIP_EMBEDDING_WARMUP=1 uv run python scripts/dump_openapi.py
cd frontend && npm run generate
```
and commit `openapi.json` + `frontend/lib/api-types.ts`.

### 2.1 Critical Bug Fixes

1. **`unit=authors` external-author inflation (`filters.py`):**
   - Change `unit_count("authors")` from `func.count(distinct(AuthorWork.author_pure_uuid))` to `func.count(distinct(Author.pure_uuid))`.
   - Because `Author` is joined with `Author.confirmed.is_(True)` (when `institution.require_confirmed_affiliation`), `COUNT(DISTINCT Author.pure_uuid)` automatically ignores NULL `Author` rows from `LEFT OUTER JOIN` (`outer=True`), so external co-authors are never counted, while preserving rows with 0 confirmed authors when needed.
   - Verify on live/fixture that `publishers?unit=authors` never exceeds `summary?unit=authors` (`share <= 1.0`).
2. **Counting units:**
   - Keep `CitedUnit = Literal["references", "cited", "citing", "authors"]` in the API for backward compatibility, while fixing `unit=authors`.
   - UI switcher exposes only the two additive units: **`References`** (`references`) and **`Cited works`** (`cited`).
3. **`summary.totals.publishers` consistency (`summary.py`):**
   - Count distinct `top_publisher_id` WHERE `top_publisher_id IS NOT NULL AND top_publisher_id != NO_PUBLISHER_ID` (excludes both `Unknown publisher` and `No publisher` so it matches real named publishers).
4. **Stop burying `Unknown publisher` on page 69 (`common.py`):**
   - In `_order_publishers`, remove the final `rows.sort(key=lambda r: r.publisher_id is None)` pass for numeric sorts (`uncovered`, `needs`, `references`, `share`, `deal`, `breadth`, `age`, `growth`) so `Unknown publisher` ranks naturally by its metric (just like `No publisher`). Keep `publisher_name is None` last ONLY when `sort == "name"`.
   - Same for `_order_journals` (`source_id == "none"` ranks naturally on numeric sorts, last on `name`).

### 2.2 New & Updated Response Fields (`schemas/cited.py` & `schemas/__init__.py`)

1. **`CitedTotals`**, add exact deal-vs-need breakdown:
   - `needs_access_covered: int = 0` (`need_condition AND deal_id IS NOT NULL`)
   - `needs_access_uncovered: int = 0` (`need_condition AND deal_id IS NULL`)
   - `needs_access_uncovered_share: float = 0.0` (`needs_access_uncovered / count`)
   - `citing_works: int = 0` (distinct `pure_uuid` matching filters, for the 1-line explainer `N UT works -> M references -> K cited works`)
2. **`CitedPublisherRow`**, add:
   - `needs_access_uncovered: int = 0`
   - `needs_access_uncovered_share: float = 0.0` (`needs_access_uncovered / references`)
   - `imprint_count: int = 0` (total imprints before `LIST_IMPRINT_CAP = 5` slicing)
3. **`CitedPublisherDetail`**, add:
   - `needs_access_uncovered: int = 0`
   - `needs_access_uncovered_share: float = 0.0`
4. **`CitedJournalRow`**, add:
   - `needs_access_uncovered: int = 0`
   - `needs_access_uncovered_share: float = 0.0`
5. **`CitedWorkRow`**, add:
   - `in_deal: bool = False` (`bool_or(deal_id IS NOT NULL)`)
   - `cited_by_count: int | None = None` (global OpenAlex citation count, already fetched in `_work_page_stmt`)
6. **New Scenario Endpoint** (`GET /api/v1/{inst}/cited/scenario`):
   - `CitedScenarioRow`: `publisher_id: str | None = None`, `publisher_name: str | None = None`, `references: int`, `needs_access: int`, `needs_access_uncovered: int`, `in_deal: int`, `deal: CitedDealBrief | None = None`
   - `CitedScenarioResponse`: `total_references: int`, `total_needs_access: int`, `total_needs_access_uncovered: int`, `rows: list[CitedScenarioRow]` (sorted by `needs_access_uncovered desc, needs_access desc, references desc`).
   - Export `CitedScenarioRow`, `CitedScenarioResponse` from `schemas/__init__.py`, and `scenario` from `services/cited/__init__.py`.

### 2.3 Endpoint-by-Endpoint Changes & Performance (<500 ms Uncached)

1. **`GET /cited` (`summary.py` & `facets.py`):**
   - Use `cited_reference_rollup` for `_totals_stmt` and for all 10 rollup-covered facets (`pub`, `imprint`, `stype`, `wtype`, `oa`, `lic`, `field`, `deal`, `lang`, `ctype`) whenever `can_use_rollup(filters, unit, drop=dim)`.
   - Compute `needs_access_covered`, `needs_access_uncovered`, and `citing_works` in `summary.py`.
   - Fix `publishers` count to exclude `None` and `NO_PUBLISHER_ID`.
   - Keep `src` and `units` facets reading `cited_reference_facts`. Note: for `imprint` facet on rollup, `host_org_id` for `no-publisher` holds the source id; if `host_org_name` is null or institution-typed on `no-publisher`, fall back to `host_org_name` or join `journals` by `openalex_id = host_org_id` (tiny lookup) or fall back to facts ONLY for `no-publisher` imprints.
2. **`GET /cited/publishers` & `/publishers/{p_id}` (`publishers.py`):**
   - Accept `sort: Literal["uncovered", "needs", "references", "share", "deal", "breadth", "age", "growth", "name"] = "uncovered"` (default `"uncovered"` so the #1 uncovered reading gap rises to the top; `"needs"` remains fully supported).
   - Fix `deal` sort key to sort by `r.in_deal_share` (matching what is displayed first).
   - Fix `_growth`: exclude an incomplete current calendar year (`years[-1] == date.today().year`) when at least 4 years exist (`complete = years[:-1] if years and years[-1] == date.today().year and len(years) >= 4 else years`), comparing last 2 complete years vs. first 2 years.
   - **Page-first enrichment (key latency win):**
     - First run the single fast publisher aggregate (`top_publisher_id`, `top_publisher_name`, `refs`, `needs`, `uncovered`, `in_deal`, `oa0..6`), using `cited_reference_rollup` when `can_use_rollup(filters, unit)`.
     - When `sort in ("uncovered", "needs", "references", "share", "deal", "name")`, sort the lightweight aggregate rows, slice `[offset : offset + limit]` (50 rows), and run the expensive enrichment queries (`medians`, `citing_works`, `cited_works`, `authors`, `faculties`, `pub_years`, `imprints`, `deals`) **filtered to ONLY those 50 `top_publisher_id`s**! (For `sort in ("breadth", "age", "growth")` or `publishers.csv`, run full-table enrichment as before.)
     - Count total distinct imprints per publisher (`imprint_count`) before slicing `[:LIST_IMPRINT_CAP]`.
   - In `publisher_detail`:
     - Add `.order_by(_F.citing_year)` to `_oa_year_stmt` (and rollup equivalent) so `no-publisher` trend years are always sorted ascending!
     - Return `needs_access_uncovered` and `needs_access_uncovered_share`.
     - Use rollup for `header`, `share`, `trend` when eligible.
3. **`GET /cited/scenario` (`publishers.py` or `scenario.py`):**
   - Single query over `cited_reference_rollup` (when eligible, else `cited_reference_facts`) grouped by `(top_publisher_id, top_publisher_name)` computing `references`, `needs_access`, `needs_access_uncovered`, `in_deal`, joined with `OpenalexPublisher` and `_deals_with_pids` (rollup already carries `deal_id`, so joining `Deal` + `Publisher` on `rollup.deal_id` avoids touching `deal_journals` completely and runs in <30 ms!).
   - Cached in `FACET_CACHE`.
4. **`GET /cited/trend` (`trend.py`):**
   - Use `cited_reference_rollup` when `can_use_rollup(filters, unit)` for `_top_publisher_ids`, `_year_totals`, `_oa_share`, `_series_counts`, `_other_counts`, `_split_parts`.
   - Default `series` remains `"top:10"` in router for API compatibility (UI defaults to `"top:5"`).
   - Remove sequential awaits: once `selected` is known (1 fast rollup query), run `year_totals`, `names`, `per1000` (only when `measure == "per1000"`!), `oa_share`, `series_counts`, `other_counts` (if `other`), and `split_parts` (if `split`) **all concurrently in one `together()` call**!
   - Add `.order_by(citing_year)` in `_split_parts` and `_oa_share`.
   - Clamp `smooth` to `ge=0, le=1`? Keep `ge=0, le=3` in router for backward compatibility while UI only exposes `0` (None) and `1` (3-year mean).
5. **`GET /cited/age` (`age.py`):**
   - **Split cache:** cache the threshold-independent base (`percentiles`, `histogram` for ages `<0`, `0..29`, `30+`, `heatmap`, `publisher_percentiles`, and per-publisher `(age_years, need)` or bucket counts) separately from `threshold`, so changing `threshold` is near-instant (<10 ms) without re-scanning the table!
   - Include negative ages (`age_years < 0`) in `histogram` as first bucket `CitedAgeBucket(label="<0", max_age=-1, oa=...)` whenever any negative-age rows exist in the filter set (query `WHERE age_years IS NOT NULL` instead of `age_years >= 0`).
   - Compute `older_share` denominator over `age_years IS NOT NULL` (not all rows including null ages).
   - Return `overall.window_closed_share` using `need_condition(filters)` (already does; UI label will now follow `need`).
6. **`GET /cited/journals` (`journals.py`):**
   - Accept `sort: Literal["uncovered", "needs", "references", "share", "deal", "breadth", "age", "name"] = "uncovered"`.
   - Fix `deal` sort to sort by `in_deal_share`.
   - **Page-first enrichment (eliminates 15.5 s cold load and >30 s timeout!):**
     - Run a lean SQL aggregation over `cited_reference_facts` grouped by `source_id` (computing `refs`, `needs`, `uncovered`, `in_deal`, `oa0..6`, `min(source_type)`, `min(top_publisher_id)`, `min(top_publisher_name)`, `min(journal_issn_l)`, with no joins to the 709 MB `journals` or 320 MB `cited_works` tables during the full scan!).
     - For aggregate sorts (`uncovered`, `needs`, `references`, `share`, `deal`), sort & slice the **50 page `source_id`s FIRST** (and get `total` count), then enrich **ONLY those 50 `source_id`s** with `Journal.title`/`issn_l`, `CitedWork.source_name`, `OpenalexPublisher.display_name`, `citing_authors`, `citing_works`, `median_age`, `trend` sparklines, and `deals`!
     - Only compute full-set enrichment for `journals.csv` or `sort in ("breadth", "age", "name")` (and for `name`/`breadth`/`age`, keep fast two-level SQL queries with `Author.pure_uuid` fixed).
7. **`GET /cited/works` (`works.py`):**
   - Add `q: Annotated[str | None, Query(max_length=200, description="Substring match on title or DOI")] = None` on `/works` and `/works.csv`.
   - When `q` is provided, join `CitedWork` in `_work_core` and `_work_total_stmt` with `or_(CitedWork.title.ilike(f"%{q}%"), CitedWork.doi_normalized.ilike(f"%{q}%"))`.
   - Add `in_deal: bool` (`func.bool_or(_F.deal_id.is_not(None))`) and `cited_by_count: int | None` to `CitedWorkRow`.
   - Always use the fast `unit="references"` path in `_work_core` regardless of `unit` (since Works counts distinct `citing_works` and `citing_authors` per cited work; `sort="cited"` still uses `refs`). Eliminates the 9.4 s `unit=authors` penalty!
8. **Flat Spreadsheet-Usable CSV Exports:**
   - `trend.csv`: header `["id", "name", *[str(y) for y in data.years]]`, one numeric cell per year (for `series`, `other`, and `split` rows).
   - `age.csv`: header `["label", "max_age", "total", "gold", "hybrid", "diamond", "bronze", "green", "closed", "unknown"]`.
   - `publishers.csv`: flat columns: `publisher_id, publisher_name, references, share, needs_access, needs_access_share, needs_access_uncovered, needs_access_uncovered_share, in_deal, in_deal_share, deal_name, deal_end_year, citing_works, cited_works, citing_authors, faculties, median_age, growth, imprint_count, oa_gold, oa_hybrid, oa_diamond, oa_bronze, oa_green, oa_closed, oa_unknown`.
   - `journals.csv`: flat columns: `source_id, issn_l, name, source_type, publisher_id, publisher_name, references, share, needs_access, needs_access_share, needs_access_uncovered, needs_access_uncovered_share, in_deal, in_deal_share, deal_name, deal_end_year, citing_works, citing_authors, median_age, in_app, oa_gold, oa_hybrid, oa_diamond, oa_bronze, oa_green, oa_closed, oa_unknown`.
   - `works.csv`: add `in_deal` and `cited_by_count` columns.

---

## 3. Frontend Architecture & File Ownership Split

Zero file overlap between the three frontend workers:

### 3.1 `charts` Worker (Already Running)
Owns ONLY `frontend/components/charts/{line-chart,histogram,heatmap,sparkline}.tsx` and chart tests:
- `LineChart`: `hiddenIds`, `highlightId`, `scatterMarker?: { x: number; y: number; label?: string; color?: string }`, `xTickStep`, color-swatch sorted hover tooltip positioned cleanly inside the plot, crosshair dots.
- `Histogram`: custom hover/focus tooltip card with swatches + keyboard arrows, horizontal gridlines, edge-clamped marker label, auto-thinned x labels.
- `Heatmap`: `xTickStep` + smart 5-year tick thinning (no clipped 38-year mashup), live hover/focus readout bar.

### 3.2 `fe-shell` Worker
Owns:
- `frontend/app/[inst]/cited/page.tsx`
- `frontend/app/[inst]/cited/page-client.tsx`
- `frontend/components/cited/summary-header.tsx`
- `frontend/components/cited/filters.tsx`
- `frontend/components/cited/shared.tsx`
- `frontend/components/cited/cited-params.ts`
- `frontend/components/year-filter.tsx`
- `frontend/messages/en/cited.json`

Detailed changes:
1. **SSR Seeding (`app/[inst]/cited/page.tsx`):**
   - Follow `app/[inst]/collaborations/page.tsx`: parse `searchParams` with `readCitedParams`, fetch `citedSummaryRequest` (and `citedPublishersRequest` when `tab === "publishers"`) via `fetchForRender`, and wrap `<CitedPageClient />` in `<Seeds entries={[...]}>`.
2. **Top Nav Year Filter (`components/year-filter.tsx` & `page-client.tsx`):**
   - In `year-filter.tsx`: when `pathname.startsWith(\`/${inst}/cited\`)`, clamp the selectable `fromYear` floor to `Math.max(start ?? 1900, 2020)` (or show a clearer hint) so users can't accidentally pick 2010–2019 and blank the page.
   - In `page-client.tsx`:
     - **URL `cy` takes precedence over `localStorage`:** `cy: params.filters.cy ?? cyOf(year_from, year_to)` so shared URLs with `?cy=2022-2024` are never silently overridden by a stale global year selection.
     - Show a clear inline citing-year scope badge in the header/above tabs (e.g. `UT publication years (citing): 2020–2026` or the active range), and if the user's global range predates `summary.coverage.from_year`, show a non-blocking warning note (`"Cited data starts in 2020; earlier years have no records."`).
3. **Fix Active Filter Chips (`page-client.tsx`):**
   - `clean === false`: chip label uses `t("filters.cleanIncludedChip")` (`"Including retracted works and paratext"`), NOT `"Leave out retracted works and paratext"`.
   - `need`: **exclude `need` from `ActiveFiltersBar` chips** (and from `activeFilterCount`), because `NeedSwitch` is a persistent metric definition control, not a corpus filter, and `Clear all filters` preserves `params.filters.need`!
   - `level`: only emit a `level` chip (and count it in `activeFilterCount`) when `(f.units?.length ?? 0) > 0`!
   - Keep `pick` intact when switching between `scenario` and `trend` (only drop unrelated tab-local params), OR let `trend` have its own publisher picker without dead `Picked` UI.
4. **Header & KPI Strip (`summary-header.tsx`):**
   - Add 1-line mental-model flow under the title:
     `{citingWorks} {inst} publications ({cyRange}) → {references} references → {citedWorks} cited works across {publishers} publishers`
   - Update the 5 headline KPI cards to answer the core question directly:
     1. **`References`** (or `Distinct cited works` when `unit === "cited"`): `formatInt(totals.count)`
     2. **`Distinct cited works`** (or `Publishers` when `unit === "cited"` so cards don't duplicate!). Keep card 1 = active unit count (`References` / `Cited works`), card 2 = `Publishers` (`formatInt(totals.publishers)`), card 3 = `Needs access` (`formatInt(totals.needs_access) (pct)`), card 4 = `Covered by deals` (`formatInt(totals.needs_access_covered)` + `% of needs access`, tooltip clarifying publishing deals vs library subscriptions), card 5 = **`Uncovered gap`** (`formatInt(totals.needs_access_uncovered) (pct of total)` highlighted subtly!).
   - Add a 1-line caveat under the KPI strip: *"Deal coverage reflects agreements in the publishing deals register; separate library subscriptions are not included."*
   - Restrict the `Counting unit` switcher to the two additive units: **`References`** (`references`) and **`Cited works`** (`cited`), with a concise 1-line hint explaining the difference (`"References count every citation edge; cited works count each referenced work once."`).
5. **Filter Sidebar Overhaul (`filters.tsx`):**
   - Visually split into two clearly titled groups:
     - **Group 1 (UT publications, citing side):** `Faculty / group / institute` (default open), `Citing work type`.
     - **Group 2 (Cited literature, cited side):** `Open access status` (default open, **with color swatches** via `citedOaColor(f.value)`!), `Deal coverage` (default open), `Source type` (default open), `Publisher` (default open), `Imprint`, `Journal or source`, `Type of cited work`, `Topic field`, `Cited works published`, `Citation age (years)`, `Licence`, `Language`, `Corpus`.
   - Format all raw facet labels cleanly:
     - `none` in `src`, `lic`, `lang`, `field`, `wtype`, `ctype`, `stype` → `t("filters.notRecorded")` (`"Not recorded"`).
     - `wtype` & `ctype` → use `workTypeLabel(tc, value)` (falling back to title-cased hyphen-to-space string for slugs like `conferenceobject` → `"Conference object"`, `bookpart` → `"Book part"`).
     - `lic` → friendly licence formatter (`cc-by` → `CC BY`, `cc-by-nc-nd` → `CC BY-NC-ND`, `other-oa` → `Other OA`, `public-domain` → `Public domain`, etc.).
     - `pub` → use `publisherRowLabel` with short common-name aliases!
   - Add a subtle `"Showing top 200"` hint under the search box of capped searchable facets (`group.values.length >= 200`).
   - Put `RangeControl` `From` / `To` side-by-side (`grid-cols-2 gap-2`) with placeholders (`2015` / `2026` for years, `0` / `30` for age) and an inline validation message when `from > to` instead of silently ignoring.
6. **Shared Helpers (`shared.tsx` & `cited-params.ts`):**
   - Add **`OaLegend`** component (compact horizontal dot legend for the 7 OA groups, optional `compact` prop) exported for `PublisherTable`, `JournalsTab`, `AgeTab`, and `PublisherDrawer`.
   - Add **`CITED_PUBLISHER_ALIASES`** inside `publisherRowLabel` so verbose OpenAlex legal names display cleanly:
     - `Institute of Electrical and Electronics Engineers` → `IEEE`
     - `Multidisciplinary Digital Publishing Institute` → `MDPI`
     - `Informa` → `Informa (Taylor & Francis)`
     - `Elsevier BV` → `Elsevier`
     - `Association for Computing Machinery` → `ACM`
   - Add **`fmtGrowthPp(value: number | null | undefined)`**: formats percentage-point deltas cleanly as `+1.7 pp`, `-0.9 pp`, `0.0 pp` (never `-0%` and never `+<0.1%`!).
   - In `cited-params.ts`:
     - Add `"uncovered"` to `TAB_SORTS.publishers` and `TAB_SORTS.journals`.
     - Add `q?: string` (Works tab search) to `CitedParams` (round-tripped via `?q=...`).
     - Add `"cited_by"` to `TAB_SORTS.works`.
     - Normalize `unit`: default `"references"`, accept `"cited"` (and gracefully keep `"citing"`/`"authors"` if manually typed in URL, or coerce? Coerce unknown to `"references"`, allow `"references" | "cited"` in UI).
7. **Complete i18n Keys (`frontend/messages/en/cited.json`):**
   Define ALL new/updated keys up front so `fe-tabs` can use them cleanly:
   - `explainer`: `"{citingWorks} {inst} publications ({years}) → {references} references → {citedWorks} distinct cited works across {publishers} publishers."`
   - `citingYearsBadge`: `"UT publication years (citing): {range}"`
   - `citingYearsPre2020`: `"Cited reference data starts in {from}; earlier years have no records."`
   - `dealRegisterCaveat`: `"Deal coverage reflects agreements in the publishing deals register; separate library subscriptions are not included."`
   - `unitHint`: `"References count every citation; cited works count each referenced work once."`
   - `summary.needsCovered`: `"Covered by deals"`
   - `summary.needsCoveredSub`: `"{share} of needs access"`
   - `summary.uncovered`: `"Uncovered gap"`
   - `summary.uncoveredSub`: `"{share} of all {unit}"`
   - `filters.citingGroup`: `"UT publications (citing)"`
   - `filters.citedGroup`: `"Cited literature"`
   - `filters.notRecorded`: `"Not recorded"`
   - `filters.topCapNote`: `"Showing top {count}"`
   - `filters.rangeInvalid`: `"From must be less than or equal to To."`
   - `filters.cleanIncludedChip`: `"Including retracted works & paratext"`
   - `publishers.columns.uncovered`: `"Uncovered"`
   - `publishers.columns.breadth`: `"Breadth"`
   - `publishers.columns.growthTitle`: `"Percentage-point change in share between the first two and last two complete citing years"`
   - `publishers.viewUncovered`: `"Uncovered gap"`
   - `publishers.viewAllClosed`: `"All closed"`
   - `publishers.openDrawer`: `"Show detail for {name}"`
   - `publishers.imprintsCapped`: `"Showing top {shown} of {total} imprints"`
   - `drawer.scopePublisher`: `"Whole publisher"`
   - `drawer.scopeImprint`: `"Journals shown for imprint {imprint}; trend, age, faculties and deals cover {publisher}."`
   - `drawer.trend`: `"Yearly open access trend"`
   - `drawer.faculties`: `"Top citing org units"`
   - `tabs.journals.title`: `"Journals & sources"`
   - `tabs.journals.uncoveredHead`: `"Uncovered"`
   - `tabs.journals.filterAll`: `"All sources"`
   - `tabs.journals.filterJournal`: `"Journals"`
   - `tabs.journals.filterBooks`: `"Books & proceedings"`
   - `tabs.journals.filterRepo`: `"Repositories"`
   - `tabs.trend.searchPlaceholder`: `"Add publisher to chart…"`
   - `tabs.trend.legendHint`: `"Click a publisher to solo or toggle its line."`
   - `tabs.trend.measures.count`: `"{unit}"`
   - `tabs.trend.measures.shareUnit`: `"Share of all {unit}"`
   - `tabs.trend.measures.per1000Unit`: `"{unit} per 1,000 citing works"`
   - `tabs.age.overallTitle`: `"Overall citation age"`
   - `tabs.age.windowNeedLabel`: `"Needs access in threshold window"`
   - `tabs.age.negBucketNote`: `"Negative ages (<0) reflect preprints or ahead-of-print citations."`
   - `tabs.works.searchPlaceholder`: `"Search title or DOI…"`
   - `tabs.works.inDealHead`: `"Deal"`
   - `tabs.works.inDealBadge`: `"In deal"`
   - `tabs.works.citedByHead`: `"Global citations"`
   - `tabs.works.fetchedLabel`: `"Hide works missing from OpenAlex"`
   - `tabs.works.fetchedHint`: `"Excludes cited works that returned 404 in OpenAlex and have no bibliographic metadata."`
   - `tabs.scenario.quickPickLabel`: `"Top uncovered publishers"`
   - `tabs.scenario.afterSub`: `"{count} of {open} remaining uncovered needs-access {unit}"`
   - `tabs.scenario.withDealNote`: `"{count, plural, one {# picked publisher already has} other {# picked publishers already have}} a current deal; the after figure counts only their uncovered needs-access {unit}."`
   - `tabs.scenario.paretoPicked`: `"Your pick ({count, plural, one {# publisher} other {# publishers}}): {share} of needs-access {unit}"`

### 3.3 `fe-tabs` Worker
Owns:
- `frontend/lib/api.ts` (cited section only), `frontend/lib/query-keys.ts` (cited section only), `frontend/hooks/use-api.ts` (cited hooks only)
- `frontend/components/cited/publisher-table.tsx`
- `frontend/components/cited/publisher-drawer.tsx`
- `frontend/components/cited/trend-tab.tsx`
- `frontend/components/cited/age-tab.tsx`
- `frontend/components/cited/journals-tab.tsx`
- `frontend/components/cited/works-tab.tsx`
- `frontend/components/cited/scenario-tab.tsx`
- Frontend Vitest tests in `frontend/tests/cited*.test.ts(x)`

Detailed changes:
1. **API Client & Hooks (`lib/api.ts`, `lib/query-keys.ts`, `hooks/use-api.ts`):**
   - Add `CitedScenarioResponse`, `CitedScenarioRow`, `citedScenarioRequest`, `fetchCitedScenario`, `qk.citedScenario`, `useCitedScenario`.
   - Add `q?: string` parameter to `citedWorksRequest`, `fetchCitedWorks`, `qk.citedWorks`, `useCitedWorks`.
   - Default `citedTrendRequest` `series` to `"top:5"`.
2. **Publishers Tab (`publisher-table.tsx` & `publisher-drawer.tsx`):**
   - Render `<OaLegend />` above the table.
   - Add quick sort toggle pills (`Uncovered gap` [default] | `All needs access`) above the table.
   - Trim table from 11 dense columns to **8 scannable columns**:
     1. `Publisher` (chevron expands imprints; **clicking publisher name** opens `PublisherDrawer` directly at publisher scope!)
     2. `{Unit}` + share sub-label (e.g., `277,474` / `23.7%`)
     3. `Uncovered` (count + % of row, default sort desc)
     4. `Needs access` (count + % of row)
     5. `In deal` (% + deal name/end year, sorts by `in_deal_share`)
     6. `OA split` (`<OaBar />`)
     7. `Breadth` (`5,153 authors · 5 fac.` with tooltip showing citing works too, sorts by `breadth`)
     8. `Age / Trend` or separate compact `Median age` + `Growth` (`fmtGrowthPp` with explanatory tooltip) + `Trend` sparkline (keep readable without horizontal overflow; 9 compact columns total if Growth+Sparkline stay separate, merging Count+Share and CitingWorks into Breadth!).
   - Imprint expand row: show `"Showing top {shown} of {row.imprint_count} imprints"` when `row.imprint_count > row.imprints.length`.
   - `PublisherDrawer`:
     - Works at both **publisher scope** (clicking publisher name) and **imprint scope** (clicking an imprint), with a clear scope note (`drawer.scopeImprint`) when opened from an imprint.
     - **Render `detail.data.trend`** as a stacked OA `<Histogram />` per citing year!
     - **Render `detail.data.faculties`** as compact horizontal bars / list!
     - Include `<OaLegend />` in the drawer.
3. **Yearly Trend Tab (`trend-tab.tsx`):**
   - Default `series` to `"top:5"` (options: `Top 5`, `Top 10`, `Top 20`, plus custom picked publishers via an inline publisher search input right on the Trend tab!).
   - Distinct **non-OA categorical palette** (`SERIES_COLORS` using high-contrast chart colors distinct from `--oa-*`, e.g., `#2563eb`, `#dc2626`, `#7c3aed`, `#0891b2`, `#ea580c`, `#4f46e5`, `#be185d`, `#0d9488`, `#b45309`, `#6d28d9`, `#0284c7`, `#e11d48`, `#4338ca`, `#059669`, `#9333ea`, `#c2410c`, `#1d4ed8`, `#a21caf`, `#0f766e`, `#b91c1c`, 20 distinct colors in total!).
   - Interactive legend: clicking a publisher toggles/solos it (`hiddenIds` / `highlightId` passed to `LineChart`).
   - Smoothing options: `None` (`0`) and `Three-year mean` (`1`) only (remove 5-year and 7-year options).
   - Measure labels reflect the active unit (`unitLabels[params.unit]`) instead of hardcoding `"References"`.
4. **Age Tab (`age-tab.tsx`):**
   - Move the 5 overall stat cards into a dedicated `"Overall citation age"` section at the **top** of the tab (above the histogram).
   - Add `<OaLegend />` above the histogram.
   - **Instant client-side threshold slider:** keep local `localThreshold` state that immediately updates the marker line and computes overall `older_share` & `window_need_share` directly from `age.data.histogram` buckets (`0 ms` lag while dragging!), and debounce URL/API sync (`300 ms`) so the per-publisher table updates smoothly without hammering the backend on every tick!
   - Show `<0` bucket cleanly with `tabs.age.negBucketNote` when present.
   - Pass `xTickStep={5}` to `Heatmap` (clean 5-year labels).
   - Make `Age per publisher` table sortable client-side (by Publisher, Count, Median, Older %, Needs in window %) and label the last column dynamically (`tabs.age.windowNeedLabel`).
5. **Journals & Sources Tab (`journals-tab.tsx`):**
   - Title: `"Journals & sources"`.
   - Quick source-type pill bar (`All sources` | `Journals` | `Books & proceedings` | `Repositories`) wired directly to `params.filters.stype`.
   - Render `<OaLegend />`, add `Uncovered` column (default sort `"uncovered"`), unify pager to `CardPager` and column order to match `PublisherTable`.
6. **Cited Works Tab (`works-tab.tsx`):**
   - Add debounced title/DOI search `<Input>` (`params.q`).
   - Add `In deal` badge column and sortable `Global citations` (`sort="cited_by"`) column.
   - Always pass `"references"` as `unit` to `useCitedWorks` (and remove misleading `"The counting unit is ..."` caption since Works always counts distinct citing works and authors).
   - Update fetched checkbox copy to `"Hide works missing from OpenAlex"`.
7. **Deal Scenario Tab (`scenario-tab.tsx`):**
   - Replace the 18-request `useAllCitedPublishers` loop with a single `useCitedScenario(params.filters, params.unit)` call!
   - Compute exact `openNeeds` and `openPickedNeeds` directly from `row.needs_access_uncovered` (excluding `no-publisher` and `none` from the negotiable denominator or displaying negotiable vs. non-negotiable transparently!).
   - Add one-click quick-pick chips for the **Top 15 uncovered publishers** (showing uncovered count) above/next to the search box.
   - Plot the user's **actual picked set** on the Pareto `LineChart` via `scatterMarker={{ x: scenario.pickedCount, y: scenario.pickedNeedsShare * 100 }}` (no longer misleadingly placing the dot on the theoretical top-N curve!), and show `tabs.scenario.paretoPicked` alongside `sizeRank`.
   - Respect active unit labels in cards (`unitLabels[params.unit]`).

---

## 4. Verification & Live Deployment Checklist

1. **Backend CI gates:**
   - `cd backend && uv run ruff check src tests jobs scripts`
   - `cd backend && uv run ruff format --check src tests jobs scripts`
   - `cd backend && uv run ty check src jobs tests scripts --exit-zero-on-warning`
   - `cd backend && uv run lint-imports`
   - `cd backend && uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head` (on test DB)
   - `cd backend && uv run pytest -q`
2. **OpenAPI & Type Generation:**
   - `cd backend && JB_SKIP_EMBEDDING_WARMUP=1 uv run python scripts/dump_openapi.py`
   - `cd frontend && npm run generate`
   - Verify `git diff openapi.json frontend/lib/api-types.ts` is clean and committed.
3. **Frontend CI gates:**
   - `cd frontend && npm run lint`
   - `cd frontend && npm run format:check`
   - `cd frontend && npm run lint:cycles`
   - `cd frontend && npm run test`
   - `cd frontend && npm run build`
4. **Live Deployment & Post-Deploy Audit:**
   - Run `./deploy.sh` from repo root; verify `docker compose ps` all healthy and `cited_reference_rollup` populated in `journal-browser-db-1`.
   - Benchmark all uncached live API endpoints (`?cy=2022-2025`, `?unit=cited`, `/publishers`, `/publishers/P4310320990`, `/scenario`, `/trend`, `/age`, `/journals`, `/works`) and verify ~500 ms target and zero timeouts.
   - Cross-check live API numbers against PostgreSQL:
     - `summary.totals.needs_access_uncovered == 235,087` (clean default)
     - `publishers?unit=authors` Elsevier count == `5,153` (NOT `33,490`!)
     - `scenario` Springer Nature uncovered == `34,753` (exact match to DB!)
     - `trend.csv`, `age.csv`, `publishers.csv`, `journals.csv` have flat columns and year headers.
