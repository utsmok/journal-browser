# Cited literature: which works the researchers cite

The cited literature page shows which publishers, journals and works the university's researchers cite, with the open access split of the cited works. Library staff use it to decide which reading deals to negotiate. The harvest behind it is `jobs/harvest_cited_works.py`, with the logic in `harvest/cited_works.py`. The design is planned in [cited-works.md](../plans/cited-works.md) and the page in [cited-works-dashboard.md](../plans/cited-works-dashboard.md).

## Where the data comes from

| System | Provides | Lands in |
|---|---|---|
| Pure (the research information system, harvested by `harvest_pure`) | The citing works: the publication records with their year, type and retired flag | `works`, the seed's citable set |
| OpenAlex (via the confirmed work identities the enrichment builds) | The OpenAlex id of each citing work, and its reference list | `work_identity`, `citing_work_refs`, `work_references` |
| OpenAlex (singleton work records) | Each cited work's title, type, year, language, journal, topics, and open access status | `cited_works`, payloads in `source_records` |
| OpenAlex (publisher lineage) + the shared `openalex_publishers` cache | The host organisations of a cited work, from its journal up to the top publisher | `cited_works.publisher_lineage*` |
| openaccess.nl, JCT/ESAC and OA Forward (the deal register, reconciled by `reconcile`) | The university's current deals and the journals they cover | `deals`, `deal_journals`, `deal_institutions`; the `deal_id` on each reference |

## What a citation means here

A citation is one entry in the reference list of a work the university published. A reference is a proxy for reading: an author can read a work without citing it, and can cite a work read through a preprint server, a colleague, or the library's print copy. The page repeats that note on every view.

## How a reference becomes a row

1. The seed takes the institution's non-retired Pure works from `JB_CITED_WORKS_FROM_YEAR` (default 2020) onward. Only works with a confirmed OpenAlex identity enter the set; a Pure work whose DOI matches no OpenAlex record stays out, and the API reports the matched share as coverage.
2. For every citing work, the harvest fetches its reference list from OpenAlex, one singleton GET per id. A Pure work with two OpenAlex records gets its reference lists merged and deduplicated, so a duplicate record never doubles a reference.
3. Every distinct cited id queues for one metadata fetch. The fetch stores the payload and projects the columns the page filters on: journal, host organisation, publisher lineage, and open access status.
4. The projection joins each reference with the cited work's columns, the citing year, and the institution's current deal that lists the cited work's journal. A journal covered by two deals takes the deal with the latest end year. A journal in no deal leaves `deal_id` empty.

## The four tables

| Table | One row is | Written by |
|---|---|---|
| `citing_work_refs` | One citable work of the institution: its Pure record, its confirmed OpenAlex id, citing year and type, and the fetch status of its reference list | `seed` |
| `work_references` | One reference edge from a citing Pure work to a cited OpenAlex work id, deduplicated per Pure work | `references` |
| `cited_works` | One distinct cited work: the fetch queue (status, attempts) plus the projected metadata the page filters on, such as title, type, year, publisher lineage, journal and OA status | `cited` |
| `cited_reference_facts` | The flat table the page reads: one edge with the citing year, the cited work's filter columns, and the current deal that covers the cited journal | `project` |

Each successful fetch of a cited work also stores the selected payload in `source_records` (source `openalex`, entity `cited_work`). The projections in `cited_works` can be rebuilt from those payloads without new API calls.

## The page's terms

- **Needs access.** A reference needs access when the cited work's `oa_status` is in the page's "need" set, `closed` by default. The page can widen the set to `bronze` (free on the publisher site today, but the publisher can close it again) and `green` (a copy in a repository). A closed work whose journal is in one of the university's current deals counts as covered: `in_deal` counts it, because access exists without a new agreement.
- **Age of a reference.** `age_years` is the citing work's publication year minus the cited work's publication year. Negative values are kept: preprints and ahead-of-print records can carry a citing year earlier than the cited year. The age is empty when either year is missing.
- **Own work.** `cited_is_own` marks references to the institution's own confirmed works. The page's own-work filter includes or excludes them, so self-citations can be separated from the reading that points outside.
- **Unknown publisher.** The page cannot name a publisher when the cited work's metadata is missing: the work is not fetched yet, OpenAlex lists no source for it, or the source has no host organisation. The row is labelled "Unknown publisher".
- **No publisher.** A cited work whose primary source is a repository (arXiv, PubMed, SSRN and Zenodo are the largest) or whose lineage roots at an institution instead of a publisher does not count under a publisher: a repository is not a publisher, and its OpenAlex lineage often roots at a university, which says nothing about a reading deal. These works stay in every total. When results are grouped per publisher, they share one "No publisher" row, the row's imprint level lists the repositories, and the row's open access split shows the share that is free to read.
- **Unknown.** A cited work not fetched yet, or one OpenAlex answers with 404, has no open access status and counts under "unknown" in the OA split. Both this group and "Unknown publisher" stay in the totals, so shares add up to 100%.
- **Clean.** By default the page leaves out references OpenAlex flags as retracted or as paratext (abstracts, errata, other non-article items). A filter switch includes them.

## The steps, in order

1. `seed` syncs `citing_work_refs` with the citable set: confirmed `work_identity` rows of non-retired works from `JB_CITED_WORKS_FROM_YEAR` onward. Pure SQL, no API calls.
2. `references` fetches the reference list of every due citing work with one singleton GET per OpenAlex id. The lists carry about 48 references per work. New cited ids queue in `cited_works` as `pending`.
3. `cited` fetches the metadata of due cited works in batches of 500, claimed with `FOR UPDATE SKIP LOCKED`, so two runs never fetch the same work. The step writes the payload, the projected columns and the status in one transaction per batch, so a killed run loses at most one batch.
4. `publishers` caches every publisher id (a `P` id) of a stored lineage in `openalex_publishers`, the same cache the journal publisher harvest uses, so publisher names match the publisher pages. Ids that are not publisher ids (repositories and institutions) are skipped.
5. `project` rebuilds `cited_reference_facts` for the institution and bumps the cache epoch. It runs at the end of every job, every 50,000 fetched cited works during a backfill, and on its own with `--project-only`. A deal change reaches the page on the next rebuild, so at most one day later.

## Freshness rules

| Setting | Default | What it controls |
|---|---|---|
| `JB_CITED_WORKS_FROM_YEAR` | `2020` | Publication year from which works enter the citing set |
| `JB_CITED_WORKS_REFS_TTL_DAYS` | `180` | Days before a fetched reference list is fetched again |
| `JB_CITED_WORKS_TTL_DAYS` | `180` | Days before a fetched cited work is fetched again |
| `JB_CITED_WORKS_CLOSED_TTL_DAYS` | `90` | Refresh window for closed cited works, because a green copy can appear in a repository after the work was cited |
| `JB_CITED_WORKS_RPS` | `20` | Requests per second of this job's client; the key's ceiling is 30, so 10 stay free for the other jobs on the key |
| `JB_CITED_WORKS_NIGHTLY_LIMIT` | `50000` | Cited works one run fetches at most when no `--limit` is passed |

The job is out of the nightly and weekly waves for now, so nothing refreshes its data automatically. Run it by hand when the data should refresh; reruns are cheap, because the TTL rules send it only after what is due. A run holds a Postgres advisory lock from start to finish, so two runs cannot overlap. The freshness table lists the source as `openalex-cited-works` and reads the runs the job records.

## What the first backfill costs

The first run fills the tables from scratch: about 30,200 University of Twente works from 2020 on, of which about 24,400 are confirmed in OpenAlex. Their reference lists hold 1,173,782 edges to 760,232 distinct cited works (measured on 2026-12-02; the edges and the queue were complete, the metadata fetch still running). Every fetch is a singleton GET, and OpenAlex bills singleton GETs $0, so the default backfill does not draw the daily key budget of $1 that list pages and searches share. At 20 requests per second, the 784,703 requests take 10 to 13 hours. `--bulk` fetches 100 cited works per list request instead (bibliofabric's `batch_get`) at $0.0001 per request: the 7,603 list requests cost about $0.80 and finish in about an hour (225 cited works per second once the lists are in, measured on 2026-12-02). The key's budget makes bulk opt-in, never the default. `--citing-year YYYY` runs one citing year at a time, so a bulk backfill can be phased across days (`--citing-year 2025 --bulk --no-limit`, then the rest).

While the first backfill runs, the page shows a notice that the trend, growth and share figures are provisional, because the works fetched so far skew old.

## What is deliberately not stored

The `references` step stores the reference lists as edges in `work_references`, not as raw payloads: one row per cited work id, merged and deduplicated per Pure work, replaced wholesale when the list is fetched again. The ingest change of 2026-12-02 stops stripping `referenced_works` from OpenAlex work payloads, but no works-stats sweep has run since, so no stored payload carries the key yet. The edge table is therefore the only complete copy.

## What the data does not cover

- Cited works that OpenAlex has no record for stay unknown. The reference list names them as bare ids at best, so the harvest cannot store metadata for them.
- OpenAlex reference lists are incomplete. About 10% of citing works list no references at all (2,426 of 24,471, measured on 2026-12-02), and conference papers are covered worse than articles. The page's coverage line counts only citing works with at least one stored reference.
- Reading without citing is invisible: a heavily used textbook or dataset that no one cites shows no demand here.
- The open access status of a cited work is the state at fetch time, not at citing time. For deal decisions that is the right state: a work that is open today needs no deal to read. The 90-day refresh of closed works keeps it current.
- The deal column knows only the deals in the register, which are mostly Dutch and European read-and-publish agreements. A subscription the library holds outside the register does not close a reference as covered.

## Running it by hand

All commands run from `backend/`. Without flags the job runs all five steps for the home institution:

```bash
uv run python jobs/harvest_cited_works.py
uv run python jobs/harvest_cited_works.py --institution ut
uv run python jobs/harvest_cited_works.py --step cited --limit 5000
uv run python jobs/harvest_cited_works.py --reproject
uv run python jobs/harvest_cited_works.py --project-only
```

`--step` runs one step only. `--limit` caps the `cited` step's fetches this run; without it the cap `JB_CITED_WORKS_NIGHTLY_LIMIT` applies, and `--limit 0` or `--no-limit` lifts it. `--bulk` switches the `cited` step to list requests of 100 ids (see above). `--citing-year` narrows the `references` and `cited` steps to one citing year. `--reproject` rebuilds the `cited_works` projections and the `cited_reference_facts` table from the stored payloads and makes no API calls, so it is safe to run at any time, for example after a code change to the projection. `--project-only` rebuilds `cited_reference_facts`, for example after a deal change. A run holds an advisory lock, so wait for a running job to finish before starting another.

On a compose deployment, run the first backfill through the backend image:

```bash
docker compose run --rm bootstrap uv run python jobs/harvest_cited_works.py --no-limit
```

Without `--bulk` the backfill takes 10 to 13 hours at 20 requests per second. Resume it by rerunning the same command: finished work stays done, and the queue continues where the run stopped. SIGINT and SIGTERM stop the job after the current batch, so a planned stop loses nothing.
