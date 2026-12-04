# Design plan for the cited works pipeline

Status: implemented on 2026-12-02 (the `feat(cited-works)` commits on `main`, from `ceedf26`); this document is the approved plan. It was written on 2026-12-02 against `main` at `0738210`. Numbers marked as measured come from read-only queries on the live database and from probe scripts against the OpenAlex API on 2026-12-02. Numbers marked as estimates were not measured. What changed during the build: the reference lists are fetched concurrently, `--bulk` goes through bibliofabric's `batch_get` with 100 ids per request and is opt-in, the nightly run applies `JB_CITED_WORKS_NIGHTLY_LIMIT` by default, and `--citing-year` phases the backfill. The ingest change of 2026-12-02 removes `referenced_works` from the OpenAlex drop list, so works-stats payloads carry it again (section 1 describes both states). The `publishers` step skips lineage ids that are not publisher ids and fetches the rest through `publishers.batch_get`, budget-gated. Repository-primary cited works land under a "No publisher" bundle row instead of "Unknown publisher". The job holds a Postgres advisory lock for the whole run; it is out of the nightly and weekly waves for now and runs only by hand, and `--reproject` rebuilds the facts table too.

The dashboard that reads this data is planned in [cited-works-dashboard.md](cited-works-dashboard.md).

## Summary of decisions

| Topic | Decision |
|---|---|
| Question answered | Which publishers, imprints and journals do UT researchers cite, and how much of that is closed |
| Proxy for reading | A reference from a UT work to another work counts as one reading of the cited work |
| Citing set | Non-retired Pure works of the institution (`works`) from 2020 onward that have a confirmed OpenAlex identity (`work_identity`, `status = 'confirmed'`) |
| Source of references | A free OpenAlex singleton GET per citing W-id with `select=id,referenced_works` |
| Source of cited metadata | A free OpenAlex singleton GET per distinct cited W-id with a fixed `select` list |
| Work queue | The `cited_works` table: one row per distinct cited W-id with a fetch status, inserted once from the reference edges |
| Raw payloads | `source_records` with `source = 'openalex'` and `entity_type = 'cited_work'` |
| Top-level publisher | The root of the OpenAlex host organisation lineage, the same rule as `canonical_from_lineage` in `harvest/publishers.py` |
| Full hierarchy | The lineage ids and names are stored per cited work; every publisher id in a lineage is registered in `openalex_publishers` |
| Serving table | `cited_reference_facts`: one row per (citing Pure work, cited W-id) with the cited attributes copied in, rebuilt by a projection step |
| Pace | 20 requests per second by default, adjustable with `JB_CITED_WORKS_RPS` |
| Run time of the first backfill | About 20 minutes for the references and about 10 to 13 hours for the cited works (estimate) |
| Feature flag | `JB_ENABLE_CITED_WORKS`, off until the dashboard ships |

## 1. Why a new harvest is needed

The plan first assumed that the stored OpenAlex payloads already hold `referenced_works`. At the time they did not: `ingest.py` stripped the key from every OpenAlex work payload before it reached `source_records`, and `jobs/strip_source_records.py` had removed it from older rows. A query on 2026-12-02 found no `works_stats` payload with the key (0 of 1,408,664 rows).

The references must therefore be fetched again. A singleton GET of one work costs $0 on OpenAlex (header `x-ratelimit-cost-usd: 0`, measured on 2026-12-02 for 3,000 citing and 1,000 cited works), so the harvest does not touch the $1 daily key budget that the list sweeps use. The rate-limit endpoint reports a ceiling of 30 requests per second for all requests of the key.

The build then removed `referenced_works` from the OpenAlex drop list, so ingest no longer strips it from any work payload and new works-stats payloads carry the lists. Rows written before the change carry none, so this harvest still fetches the lists itself, and the edge table in `work_references` remains the only complete copy.

## 2. The citing set

The starting point is the canonical list of UT works in the live database, not an OpenAlex institution filter. The `works` table holds the Pure works, and `work_identity` links a Pure work to its OpenAlex W-id once the match is confirmed. The OpenAlex `openalex_works` store is not used for selection: for institution 1 it holds 1,075,646 rows, most of them works in journals that UT publishes in, and only 75,763 of them name the UT ROR.

Measured on 2026-12-02 for institution 1, non-retired works from 2020 onward:

| Group | Works |
|---|---|
| Pure works | 30,196 |
| With a confirmed OpenAlex identity | 24,377 (81%) |
| Distinct OpenAlex W-ids for those works | 24,471 |
| No OpenAlex identity, but a DOI | 699 |
| No OpenAlex identity and no DOI | 5,120 |

Coverage differs by type. Journal articles are 97.7% matched (15,016 of 15,376), reviews 98.7%, conference objects 57% (4,195 of 7,356), reports 23% and patents 0%. The dashboard shows these numbers as a coverage line, because a publisher of conference proceedings is under-counted when half of the conference papers have no references.

Some Pure works match more than one W-id: the 24,377 works have 24,471 W-ids, so at most 94 works are affected. Their reference lists are merged and deduplicated per Pure work, so a duplicate OpenAlex record never doubles a reference.

The 699 works that have a DOI but no confirmed identity stay out of the first version. A DOI singleton GET (`/works/doi:...`) could fetch their references at no cost, but an unconfirmed match would add references from the wrong work when the DOI resolves to a different record. The existing identity pipeline is the place to confirm them. See question 2 at the end.

The lower year bound is a setting, `JB_CITED_WORKS_FROM_YEAR`, defaulting to 2020. Raising the window later only adds citing works; the queue and the projection handle the new rows without other changes.

## 3. Measured volumes and cost

A probe on 2026-12-02 fetched the reference lists of 3,000 random citing W-ids from the 2020 window:

| Measure | Value |
|---|---|
| References per citing work | 48.1 on average |
| References in the sample | 144,246 |
| Distinct cited W-ids in the sample | 128,562 |
| Distinct cited W-ids after 1,000, 2,000 and 3,000 citing works | 45,812, 89,017 and 128,562 |
| Throughput with a uniform pace of 25 requests per second | 24.9 per second, no 429 responses |

Extrapolated to all 24,471 citing W-ids, the harvest stores about 1.18 million reference edges (estimate). The number of distinct cited works grows slower than the number of citing works, with an exponent of 0.94 between 1,000 and 3,000 works. That exponent falls as the set grows, so the plan assumes 700,000 to 950,000 distinct cited works (estimate). At 20 requests per second that is 10 to 13 hours of fetching. The 24,471 citing fetches take about 20 minutes.

A full work payload is 20 KB on average. The `select` list in section 5 brings it to 4.8 KB, and to 2.5 KB without `locations`. With about 850,000 cited works the raw payloads take about 4 GB before Postgres compresses them (estimate). The live database is 34 GB and the disk has 248 GB free.

In the probes, 3 of 400 and 2 of 600 cited W-ids returned 404 (0.3% to 0.75%). None of the 600 returned a redirect, and every 200 response carried the requested id. The fetch step still follows redirects and stores the id that the response names, because OpenAlex redirects merged works.

## 4. Data model

Three new tables and one new `source_records` entity type. Every table follows the repository conventions: `Text` columns with named `CheckConstraint`s instead of enums, `institution_id` as the first primary key column on per-institution tables, and a reversible Alembic migration after `0017_journal_ingest_seq`.

### 4.1 `citing_work_refs`

One row per citing W-id. It records whether the references were fetched.

| Column | Type | Notes |
|---|---|---|
| `institution_id` | integer | FK `institutions.id`, cascade |
| `w_id` | text | Bare W-id of the citing work |
| `pure_uuid` | text | The Pure work; FK to `works` with cascade |
| `citing_year` | smallint | `works.year`, copied so that the facts table needs no join |
| `refs_count` | integer | Length of `referenced_works`; null until fetched |
| `status` | text | `pending`, `ok`, `not_found` or `failed`, with a check constraint |
| `fetched_at` | timestamptz | Null until fetched |

The primary key is `(institution_id, w_id, pure_uuid)`, because one W-id can belong to two Pure works and one Pure work can have two W-ids.

### 4.2 `work_references`

One row per reference edge, deduplicated per Pure work.

| Column | Type | Notes |
|---|---|---|
| `institution_id` | integer | FK `institutions.id`, cascade |
| `pure_uuid` | text | The citing Pure work |
| `cited_w_id` | text | Bare W-id of the cited work |

The primary key is `(institution_id, pure_uuid, cited_w_id)`, with an index on `cited_w_id`. The edges for a Pure work are replaced in one transaction when its references are fetched again.

### 4.3 `cited_works`

One row per distinct cited W-id, shared by all institutions, because the metadata of a cited work does not depend on who cites it. The table is the fetch queue and the projection of the latest payload in one place.

Queue columns:

| Column | Notes |
|---|---|
| `w_id` | Primary key, bare W-id as it appears in `referenced_works` |
| `status` | `pending`, `ok`, `not_found` or `failed` |
| `attempts` | Failed attempts since the last success |
| `fetched_at` | Last successful or 404 fetch |
| `resolved_w_id` | The id the response names, when it differs (merged works) |

Projected columns, filled from the payload by one function, `cited_work_row(payload)`, which both the fetch step and the reprojection mode call:

| Group | Columns |
|---|---|
| Identity | `doi_normalized`, `title`, `work_type`, `language`, `is_retracted`, `is_paratext` |
| Dates | `publication_year`, `publication_date` |
| Source | `source_id`, `source_name`, `source_type` (journal, conference, book series, ebook platform, repository), `source_issn_l`, `journal_issn_l` (resolved through `issn_map`), `source_is_oa`, `source_in_doaj` |
| Publisher hierarchy | `host_org_id`, `host_org_name`, `publisher_lineage` (text array, self first and root last), `publisher_lineage_names`, `top_publisher_id`, `top_publisher_name` |
| Open access | `is_oa`, `oa_status`, `oa_url`, `any_repository_has_fulltext`, `best_oa_host` (`publisher` or `repository`), `best_oa_version`, `best_oa_license`, `primary_license`, `licenses` (distinct licenses over all locations) |
| Other | `apc_list_usd`, `cited_by_count`, `primary_topic_id`, `subfield`, `field`, `domain`, `parent_w_id` (a chapter's book, from `parent_works`) |

`oa_status` passes through `canonical_oa_status` from `harvest/common.py` and keeps the check constraint that `openalex_works` uses. `best_oa_host` is `repository` when the best OA location's source has type `repository`, otherwise `publisher`.

Indexes: a partial index on `status` where it is not `ok`, and one on `top_publisher_id`.

### 4.4 Raw payloads

Each successful fetch writes the selected payload to `source_records` with `source = 'openalex'`, `entity_type = 'cited_work'` and `source_pk` set to the W-id. The fetch step writes through `IngestSession` so that the run is recorded in `harvest_runs` and the content hash skips unchanged payloads on a refresh. The existing retention job (`jobs/prune_source_records.py`) keeps only the newest version per W-id.

The reference lists of the citing works are not stored raw. `work_references` is their full content, and a new fetch takes about 20 minutes.

### 4.5 `cited_reference_facts`

The dashboard reads one flat table. Each row is one edge from `work_references` with the citing year from `citing_work_refs`, the cited columns from `cited_works` that the filters and charts use, and two derived columns:

| Column | Definition |
|---|---|
| `age_years` | `citing_year - publication_year`; null when either is missing; negative values are kept (a preprint cited before its journal version) |
| `cited_is_own` | True when the cited W-id is a confirmed OpenAlex identity of one of the institution's own works (any year), so the dashboard can leave out UT citing UT |
| `deal_id` | The current deal of the institution that lists the cited work's journal in `deal_journals`, or null |

The deal column uses the same join as the deal pages: `deal_journals` (not excluded) to `deals` with `status = 'current'` to `deal_institutions` for the institution. A journal in two deals takes the deal with the latest `end_year`.

The projection step rebuilds the table for one institution with `DELETE` and `INSERT ... SELECT` in one transaction, which takes seconds for about 1.2 million rows (estimate). The step runs after every 500,000 fetched cited works during the backfill (50,000 until 2026-12-04, when the frequent full rewrites saturated the live host's disk), at the end of every run, and on its own with `--project-only`. It bumps the cache epoch (`ingest.bump_cache_epoch`) so that cached dashboard answers expire.

A deal change makes the deal column stale until the next rebuild. The nightly run of the job rebuilds the table, so a deal change shows on the dashboard the next day.

## 5. The harvest job

One job, `jobs/harvest_cited_works.py`, with the logic in `harvest/cited_works.py`. It runs four steps in order, and each step names itself in its error messages, as the job convention requires.

### Step 1: `seed`

The step inserts a `citing_work_refs` row with status `pending` for every citing W-id of the institution that has no row yet. It deletes rows whose Pure work was retired or whose identity is no longer confirmed, and their edges with them. The step is pure SQL and idempotent.

### Step 2: `references`

For every `pending` or `failed` row and every `ok` row older than `JB_CITED_WORKS_REFS_TTL_DAYS` (default 180), the step calls `client.works.get(w_id, select=["id", "referenced_works", "referenced_works_count"])`. It replaces the edges of the Pure work and stamps the row. A 404 sets `not_found`, and other errors set `failed` and add an attempt. The step then inserts every new `cited_w_id` into `cited_works` as `pending` with `ON CONFLICT DO NOTHING`. That insert is the stored list of distinct ids, so no later step recomputes it.

### Step 3: `cited`

The step claims a batch of 500 `cited_works` rows that are `pending`, `failed` with fewer than 5 attempts, or due for a refresh. It claims them with `FOR UPDATE SKIP LOCKED`, so two runs never fetch the same row. For each id it calls `client.works.get(w_id, select=CITED_SELECT)`:

```text
CITED_SELECT = id, doi, display_name, type, publication_date, publication_year,
  language, primary_location, best_oa_location, open_access, locations,
  apc_list, is_retracted, is_paratext, cited_by_count, primary_topic,
  parent_works, indexed_in
```

The step runs the requests concurrently and paces them with the bibliofabric client's limiter. The job builds its own client with `max_requests_per_second = JB_CITED_WORKS_RPS` (default 20) and `max_concurrency = 20`, which leaves 10 requests per second of the key's limit for the nightly waves. Each batch is one transaction that writes the raw payloads, the projected columns and the statuses, so killing the job loses at most one batch. Projection happens inside the fetch loop, so the data fills in while the job runs.

Refresh rule: an `ok` row is due again after `JB_CITED_WORKS_TTL_DAYS` (default 180). Closed works are due after 90 days, because a green copy can appear in a repository after the work was cited, and that changes whether the institution needs a deal to read it.

### Step 4: `publishers`

The step collects every publisher id in `cited_works.publisher_lineage` that is missing from `openalex_publishers` and fetches the missing ones with `client.publishers.batch_get` in chunks of 50 ids, stopping when `openalex_budget_ok` reports the daily budget spent. Ids that are not publisher ids (repository `S` ids and institution `I` ids) are skipped: the publishers endpoint would answer 404 for them. It stores the rows with the existing `_rows_for` and `_store` helpers from `harvest/publishers.py`, so `openalex_publishers` keeps one lineage cache for journals and cited works. The step then runs the projection from section 4.5.

The sample of 400 cited works showed why the lineage needs storing. 81 had a lineage of two levels and 2 had three, for example Springer Science+Business Media under Springer Nature, Nature Portfolio under Springer Nature, Taylor & Francis under Informa, and Oxford University Press under University of Oxford. The existing cache gives the same roots for the same host ids, so the publisher names on the dashboard match the publisher pages.

### Options and scheduling

| Option | Effect |
|---|---|
| `--institution CODE` | Run for one institution; default is every active institution |
| `--step NAME` | Run one step only |
| `--limit N` | Fetch at most N cited works in this run |
| `--reproject` | Rebuild the projected columns of `cited_works` and the `cited_reference_facts` table from the newest `cited_work` payloads, without API calls |
| `--project-only` | Rebuild `cited_reference_facts` only |

The job holds a Postgres advisory lock for the whole run, so two runs cannot overlap, and it stops cleanly on SIGTERM after the current batch. The first backfill is started by hand, and for now every later run is too: the job is out of the nightly and weekly waves. If it returns to a wave, the TTL rules keep each run small, and a cap per run (`JB_CITED_WORKS_NIGHTLY_LIMIT`, default 50,000 cited works, about 42 minutes) spreads the refresh of closed works over many nights.

The singleton GETs cost nothing, but the job still checks `openalex_budget_ok` once per 50 batches when a response reports a non-zero cost, as `jobs/backfill_parts.py` does, so a pricing change stops the job instead of draining the key.

## 6. What the numbers mean and where they stop

A reference is a proxy for reading. An author can read without citing, and can cite a work read through a preprint server, a colleague or the library's print copy. The dashboard says this in a note on every page.

OpenAlex reference lists are incomplete. 9% of the citing works in the first all-years sample had no references at all, and conference papers are covered worse than articles. The dashboard counts only citing works with at least one reference in its coverage line.

`oa_status` is the state at fetch time, not at the time of citing. For deciding on future reading deals that is the right state: a work that is open today needs no deal to read. The 90-day refresh keeps it close to current.

`bronze` means free to read on the publisher site without a licence. The publisher can close it again, so the dashboard counts bronze as open but shows it as its own band, and the "needs access" filter can include it.

Works without a source (4.3% of the sample) or without a host organisation (28 of 396 fetched works had an empty lineage) appear under "Unknown publisher", for metadata that is missing. A work whose primary source is a repository, or whose lineage roots at an institution instead of a publisher, shares one "No publisher" row when results are grouped per publisher; the row's imprint level lists the repositories, and its open access split shows that most of them are free to read. Both groups stay in all totals so that shares add up to 100%.

In the sample, 50% of all references and 143 of 254 closed references pointed to journals in a current UT deal. Those deals are mostly read-and-publish deals, so a large part of the closed reading is already covered. The deal column makes that visible instead of overstating the need for new deals.

## 7. Verification plan

| Check | How |
|---|---|
| Edge counts | For 20 random citing W-ids, the edge count equals `referenced_works_count` from a fresh GET |
| Projection | Unit tests of `cited_work_row` on the saved probe payloads: lineage order, root, OA fields, licence set, missing source |
| Publisher roots | For every `top_publisher_id` that also appears on a journal, `openalex_publishers.canonical_name` equals the journal's `publisher_canonical` |
| Resumability | Kill the job during step 3, restart, and check that no W-id is fetched twice and no `pending` row is lost |
| Migration | `alembic upgrade` and `alembic downgrade` on a test database |
| Throughput | The first 10,000 cited works log the rate and the count of 429 responses |

## 8. Rollout

| Phase | Content |
|---|---|
| 1 | Migration, harvest job, unit tests; a run with `--limit 5000` on live; check the numbers above |
| 2 | The full backfill in the background, started by hand outside the nightly window |
| 3 | `cited_reference_facts`, the API and the dashboard behind `JB_ENABLE_CITED_WORKS` ([cited-works-dashboard.md](cited-works-dashboard.md)) |
| 4 | Nightly scheduling, a data-pipeline page in `docs/data-pipeline/cited-works.md`, DEPLOYMENT.md entries for the new settings, and the flag turned on |

Phases 2 and 3 run in parallel: the dashboard is built against the partial data that the backfill writes.

## 9. Open questions

1. **Subscriptions.** The deal column knows only the deals in `deals` and `deal_journals`, which are mostly Dutch read-and-publish deals. Does the library have a list of its other current subscriptions, for example a KBART or ERM export? With it, "covered" could mean "UT can read it today" instead of "in a current deal".
2. **Works with a DOI but no confirmed identity.** Should the 699 works from section 2 be fetched by DOI, accepting the risk of a wrong match, or should they wait for the identity pipeline to confirm them?
3. **Own works.** Should references to UT's own works (`cited_is_own`) be left out by default? They are a different kind of reading, and many of them are open in the UT repository anyway. The plan shows them by default and offers a filter.
4. **Who sees the page.** The site is public. Should the dashboard be public like Collaborations, or visible only to admins, because it feeds deal negotiations?
