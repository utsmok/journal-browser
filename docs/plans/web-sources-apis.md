# Plan for web sources as separate API modules

Status: revised twice on 2026-12-09 after your decisions, reviewed the same day against `main` at `22b1b26`, and ready for implementation. Line numbers were checked at `0c08618`; when one is off, search for the symbol. As of 2026-12-11 the stages have shipped on `main`: the `websources` package (`f0270aa`, `00cf5e8`, `42c7202`, `e7d781e`), the drop guard and `verify_websources.py`, and the library-client swaps through bibliofabric 0.17. LTWA stayed on the HTML walk (decision 5). `docs/plans/implementation-2026-12.md` scheduled this plan together with the cited addendum and the bibliofabric backlog. The scan behind it was read-only. Section 11 lists what was verified and how.

## Summary of decisions

| Topic | Decision |
|---|---|
| New package | `backend/src/websources`, a second top-level package in the backend distribution, with one subpackage per site we read by parsing pages |
| What moves there | Fetching and parsing for openaccess.nl, OA Forward and people.utwente.nl, plus the Scimago export loader. Storing, matching and curation stay in `journal_browser.harvest` |
| Which home a source gets | Scholarly metadata with an API or a documented export goes through `bibliofabric`, as AGENTS.md already requires. Everything else we read from the web goes into `websources` |
| Public data only | No source that needs a private key is implemented. The People Pages API and the Pure API leave the plan |
| Module contract | A client takes an injected fetch function, returns typed models, never touches the database, and raises `SourceChangedError` or `AccessBlockedError` instead of returning empty results |
| Transport changes | OA Forward pages move to the WordPress REST API. OpenAIRE funding streams move to the official Graph API |
| Manual sources | Scimago and the two approved org edges are files that a person places by hand. Each gets a written procedure and a check at load time |
| Retired | The organisations walk on research.utwente.nl and its manual job. The person bindings stay for now (section 6.4) |
| Skill repos | We take the method and the failure taxonomy from both. Neither tool runs in the pipeline |

## 1. Live defects found on the way

These do not depend on the plan and should be fixed first.

**OpenAIRE renamed its filter fields, and two harvests fail.** The last successful funder harvest ran on 2026-12-06 at 03:27 UTC (`openaire_funders.updated_at` in the live database). Since then the Graph v4 API answers 400 `Unknown filter field` for `funder_short_name` and `affiliations.organization_id`.

- `harvest/funders.py:265` sends `funder_short_name`. The nightly stage `harvest_openaire_funders` failed in the last three waves, and `derive_funder_aliases` is skipped each time (scheduler log).
- `harvest/openaire.py:131` sends `affiliations_organization_id`. Stage `openaire:rug` failed in the last source wave. The UT stage uses the same filter and will fail in the next wave on Sunday 2026-12-13.

The live names are `funding.funder.shortname` on `/v4/projects` and `organizations.id` on `/v4/research-products`. Both answered 200 on 2026-12-09, so journal-browser can pass them as plain dicts today. The lasting fix belongs in bibliofabric 0.13.0, whose `ProjectsFilters` and `ResearchProductsFilters` still carry the old names (section 7). The API now lists its valid names at `<endpoint>?filter=help`, which makes a check script cheap.

**The DB-IP download uses a host that does not resolve.** `jobs/enrich_usage_geo.py:34` has `download.dbip.com`. The real host is `download.db-ip.com`, which the docstring on line 4 already names. The job has never completed, because `landing/dbip` does not exist.

**Exchange rates go stale on 2027-01-01.** `currency.py` reads the table bundled in the `currencyconverter` wheel, which ends on 2026-10-30. `year_rate` returns the January 1 rate, so it will return the October 2026 rate for 2027. The ECB publishes the same table every day at `https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip`, and `CurrencyConverter(currency_file=...)` reads that zip without conversion. The January 1, 2026 rates are identical in both files.

**Two approved parent edges are missing from the live org tree.** On 2026-10-31 the job `harvest_pure_portal.py` recorded two edges that the owner approved. `Stochastic Operations Research` and `Discrete Mathematics and Mathematical Programming` both sit under the Faculty of Electrical Engineering, Mathematics and Computer Science. Neither unit has a parent row today. The orgs rebuild deletes every `pure_orgs` row of the institution before it inserts the new ones (`harvest/pure/entities.py:246`), and the foreign key cascades into `pure_org_parents`. The job that adds the edges is manual, so nothing restored them after the rebuild of 2026-11-06. People of these two departments resolve no faculty until the edges are back.

You approved running `harvest_pure_portal.py` with `--skip-portal` and two `--curated-parent` arguments on 2026-12-09. A dry run showed that it adds nothing today, so it was not run for real and nothing was written. Both units match, but the parent name now matches two org rows. The OAI snapshot holds a second row with the faculty's name, UUID `e5bc997a-e26d-4329-a245-53fd922b32b4`. It has no type, no parent and no children. The real faculty is `9bf432ae-a131-425b-9893-a9c683a565f4`, the parent of 27 units. The job refuses a parent name that matches more than one org (`harvest/pure_portal.py:255`), so it skips both edges.

The edges can go back in with one insert that names the faculty by UUID. It skips the provenance that the job writes to `source_records` and `harvest_runs`. You approved it, and it ran on 2026-12-09, adding both rows.

```sql
insert into pure_org_parents (institution_id, org_uuid, parent_uuid, parent_name)
values
  (1, 'feb87d2b-bd3d-4343-bc74-999d4bf8a41f', '9bf432ae-a131-425b-9893-a9c683a565f4',
   'Faculty of Electrical Engineering, Mathematics and Computer Science'),
  (1, 'f747ad65-4c82-42ab-80a3-11334208dd7f', '9bf432ae-a131-425b-9893-a9c683a565f4',
   'Faculty of Electrical Engineering, Mathematics and Computer Science');
```

The nightly refresh wave then derives the authors again from the repaired tree.

The weekly source wave repeats the orgs rebuild, so without stage 1 deployed the insert has to be repeated after every wave. The next source wave runs on Sunday 2026-12-13. Stage 1 makes the edges a tracked file that a wave stage applies after each rebuild, and it pins the faculty by UUID.

The same cascade empties `pure_person_orgs` at every persons rebuild (`harvest/pure/entities.py:346`). That table held 2,319 portal bindings after a run on 2026-10-31 and is empty now. Section 6.4 covers it.

Two more readers depend on the edges. Author identity resolution and the author roster (`harvest/author_ids.py`, `harvest/authors.py`) load the org tree through `org_closure.load_org_tree`, and the cited projection (`harvest/cited_works.py`, `project`) rebuilds `cited_work_units` from `pure_org_parents`. The nightly refresh wave reruns the authors steps. The cited-works harvest is out of the waves and runs by hand (`jobs/harvest_cited_works.py`), so the cited units of the two departments stay wrong until its next run after the repair.

## 2. Inventory

Class names in the table: a *scrape* parses a page built for people. An *internal endpoint* is a request the site's own JavaScript makes. An *export* is a documented file download. A *hand-written API* is an official API called without bibliofabric.

| # | Source | Code today | Class | State on 2026-12-09 | What happens now |
|---|---|---|---|---|---|
| 1 | openaccess.nl deals | `harvest/openaccess_nl.py`, `jobs/scrape_openaccess_nl.py` | Scrape (BeautifulSoup on Drupal 11 pages) | Works. 73 overview rows, 22 current deals unchanged since October | No API on the site. `/jsonapi` 404, `?_format=json` 406, zero XHR. Module in `websources` (section 6.1) |
| 2 | OA Forward registry | `harvest/oaforward.py`, `jobs/ingest_oaforward.py` | Export (Google Sheets CSV) plus scrape of WordPress pages | Works. 1,746 rows, 19 pages landed | WordPress REST API, verified (section 6.2) |
| 3 | people.utwente.nl | `harvest/people_utwente.py`, `jobs/harvest_people_utwente.py` | Internal JSON-RPC endpoint that returns HTML tiles, plus profile HTML and photos | Works. Not scheduled pending a privacy review | No key-free API. The scrape stays and moves to `websources` (section 6.3) |
| 4 | research.utwente.nl portal | `harvest/pure_portal.py`, `harvest/pure_portal_persons.py`, `jobs/harvest_pure_portal.py`, `jobs/harvest_portal_persons.py` | RSS and HTML pages saved through the owner's browser, plus a hand-made ORCID file | Blocked for scripts. Its results were deleted by later rebuilds (section 1) | Organisations walk retired. Person bindings stay for now (section 6.4). The Pure API needs a key |
| 5 | ris.utwente.nl OAI-PMH | `harvest/pure/transport.py` | Hand-written API (official protocol) | Works. 140 sets, 168,448 research outputs | Library backlog (section 7) |
| 6 | Pure backend export | `jobs/import_pure_export.py` | Manual XML file | One-off import on 2026-11-05 | No change |
| 7 | JCT agreements | `harvest/jct.py`, `jobs/ingest_jct.py` | Export (documented, CC0, Google Sheets CSV) | Works. 546 agreements | Library backlog. Nothing is versioned |
| 8 | Jisc Open Policy Finder | `harvest/jisc_opf.py`, `jobs/harvest_jisc.py` | Hand-written API | Works | Library backlog. `bibliofabric.openpolicyfinder` wraps the same endpoint |
| 9 | OpenAIRE funding streams | `harvest/funders.py:311-331` | Internal endpoint (`portal-search`) | Works | Official Graph v4 facets, verified (section 6.6) |
| 10 | ISSN LTWA | `harvest/ltwa_abbrevs.py` through `bibliofabric.issn`, `jobs/harvest_ltwa_abbrevs.py` | Scrape inside bibliofabric (HTML table walk) | Works. 56,606 entries | No change. The CSV at issn.org is dated 2024-02-26 and 143 entries behind |
| 11 | DOAJ journals | `harvest/doaj.py`, `jobs/harvest_doaj.py` | Export (documented CSV snapshot) | Works. 23,719 journals | Library backlog. `DoajClient.journals.download_csv()` exists |
| 12 | OpenAPC | `harvest/openapc.py`, `jobs/ingest_openapc.py` | CSV files from a `master` branch | Works. Upstream commits daily | Library backlog. Versioned Zenodo releases exist |
| 13 | Scimago | `harvest/scimagojr.py`, `jobs/ingest_scimagojr.py`, browser download, seeds 2022 to 2024 | Manual download behind a bot challenge | Parser works. Data ends at 2024 | Manual procedure with a written step list (section 6.5) |
| 14 | DB-IP Country Lite | `jobs/enrich_usage_geo.py:34` | Export (documented monthly download) | Broken host name | Fix in place (section 6.7) |
| 15 | ECB exchange rates | `currency.py` through the `currencyconverter` wheel | Bundled file | Stale after 2026-10-30 | ECB history zip, verified (section 6.7) |
| 16 | Embedding model | `backend/Dockerfile` | Build-time download | Works | Pin a revision (section 6.7) |
| 17 | `scripts/analyze_oa_conflicts.py` | One-off audit script | bibliofabric batch clients for OpenAlex and Crossref works and for the DOAJ journal search, plus a DOI landing-page grep | Not scheduled | Only the landing-page grep stays hand-written. A read-only diagnostic |
| 18 | Frontend | `partner-map.tsx`, `layout.tsx` | Browser-side map tiles. Fonts at build time | Works | Out of scope |
| 19 | Manual files | Read-deals YAML, curation bundle, Emerald xlsx, ut-metadata database | Local files | Works | Out of scope |

The rest of the harvest is healthy. Twenty-seven modules call official APIs through bibliofabric, and the only request-time third-party call is doi.org content negotiation for the citation endpoint, cached for 90 days.

Three habits in the current code are worth keeping. The page scrapers save each page to the landing store before they parse it. The openaccess.nl module fails its run when a page parses to nothing (`openaccess_nl.py:421`). File fetches send the contact address in the User-Agent (`common.py:106`). The landing store holds every stored version of 70 openaccess.nl deal pages and 26 publisher pages, 546 JCT sheets and 19 OA Forward pages, which is what makes the parity checks in section 4 possible.

## 3. Target design

### 3.1 Three homes

| Kind of code | Home | Reason |
|---|---|---|
| Fetch and parse for scholarly APIs and documented exports | `bibliofabric` | The rule already in AGENTS.md. The library owns pacing, retries, models and tests |
| Fetch and parse for pages built for people, and other web data | `websources` (new) | Fragile by nature, so it needs a fast fix loop in this repo. Each module is temporary until an API exists |
| Store, match, curate, derive, serve | `journal_browser` | Unchanged |

A source is in scope only when its data is public and no private key is needed. The keys already in use for OpenAlex and Open Policy Finder are free registrations for open data. I read decision 3 as leaving those unchanged.

A source moves from `websources` to `bibliofabric` on the day a public API for it exists. The module's models are the field list for that API, so a proposal and the code cannot drift apart.

### 3.2 Layout

```
backend/src/websources/
    __init__.py
    core.py              # ResourceRef, RawPayload, Fetcher, the two errors
    openaccessnl/
        __init__.py      # OpenAccessNlClient, Publisher, Deal
        client.py        # URLs, crawl order, network only
        models.py        # the facts the site publishes, typed
        parse.py         # bytes to models, no I/O
        README.md        # site facts, request volume, what we would ask an API for
    oaforward/
    peopleutwente/
    scimago/             # export loader and format checks, no network
backend/data/org_edges/  # approved parent edges, one YAML file per institution
backend/tests/websources/
backend/tests/fixtures/websources/
```

`backend/pyproject.toml` needs two edits. The hatch target lists `src/websources` next to `src/journal_browser`, and import-linter gets `websources` as a second root package with three contracts. `websources` never imports `journal_browser`. `services` and `routers` never import `websources`. Subpackages import each other in one direction only, so a request can never end in a scrape.

### 3.3 Contract

```python
# websources/core.py
@dataclass(frozen=True)
class ResourceRef:
    url: str
    key: str       # stable id of the document, lands in raw_files.source_pk
    kind: str      # document type, lands in raw_files.entity_type

@dataclass(frozen=True)
class RawPayload:
    ref: ResourceRef
    body: bytes
    status: int
    content_type: str | None
    etag: str | None
    last_modified: str | None
    fetched_at: datetime

class Fetcher(Protocol):
    async def __call__(self, ref: ResourceRef) -> RawPayload: ...

class WebsourceError(Exception): ...
class SourceChangedError(WebsourceError): ...   # a required element is gone
class AccessBlockedError(WebsourceError): ...   # a bot wall answered
```

Rules for every module:

1. It imports the standard library, `bibliofabric`, and the parsing libraries the backend already depends on (`beautifulsoup4` with `lxml`, `pyyaml`). Models are frozen dataclasses, like the contract in `core.py`. It never opens a database session and never reads settings.
2. `client.py` does network work only. `parse.py` is pure, so every parse function runs on a file from the landing store.
3. A parse function raises `SourceChangedError` when a required element is missing. It returns `None` only for a fact the page may legitimately omit.
4. A module stores no credentials. journal-browser passes whatever a public endpoint needs to the constructor.

Storing ETag and Last-Modified needs new `raw_files` columns. The contract carries the fields now, and the migration is not part of the first phase.

### 3.4 How journal-browser calls a module

journal-browser keeps a small adapter in `harvest/common.py` on top of `download_to_landing`. It saves the bytes, records the file, and returns a `RawPayload`. The module decides which URLs exist and in which order to visit them. journal-browser decides where bytes are stored and what is written to the database.

```python
# journal_browser/harvest/openaccess_nl.py, after the move
async with OpenAccessNlClient(fetch=land) as client:
    snapshot = await client.collect(limit=limit)
for publisher in snapshot.publishers:
    await _upsert_publisher(session, publisher)
for deal in snapshot.deals:
    await _upsert_deal(session, deal)
```

Tests pass a fetcher that reads fixture files, so no test needs the network or a database.

### 3.5 Manual sources

Two inputs arrive as files that a person places by hand: the Scimago export and the approved org edges. One rule covers both.

1. The tracked copy lives in `backend/data/` and is committed, so a fresh install starts with it.
2. A loader in the repository reads it and checks the content at load time. A wrong year, a missing column or an unknown name fails the step.
3. DEPLOYMENT.md holds the procedure to repeat for a new file, with links, format and target path.

### 3.6 Evidence that depends on rebuilt tables

`rebuild_pure_orgs` and `rebuild_pure_persons` delete every row of the institution and insert new ones. Foreign keys with `ondelete=CASCADE` then remove everything that pointed at the old rows. Three tables hang on them this way. `pure_org_parents` and `pure_person_orgs` are defined in `models/pure.py`, and `people_utwente_person_orgs` in `models/people.py:114-122`.

Any step that fills one of these tables runs in the wave after `pure-entities:$code`, never by hand between waves. Stage 1 does this for the org edges. The people.utwente.nl harvest gets the same place on the day it is scheduled.

## 4. Detecting and repairing breaks

### 4.1 Failure classes

The classes come from api-anything. The first two are new, the rest already exist in bibliofabric.

| Class | Signal | Raised | Effect in journal-browser |
|---|---|---|---|
| drift | HTTP 200, but a required selector, header or label is missing, or the body is a login or error page | `SourceChangedError` | The step fails before any row is written. The freshness page shows the failed run |
| blocked | 403 with `cf-mitigated: challenge`, a "Just a moment" page, a captcha | `AccessBlockedError` | The step fails. No retry beyond the transient statuses |
| auth | 401 or 403 from a keyed API | `AuthError` | The step fails with a message naming the missing key |
| rate | 429 | `RateLimitError` | Retry-After is honored, as today |
| input | Unknown kind, malformed URL | `ConfigurationError` | Programmer error, fails in tests |
| error | 5xx, timeout, network | `APIError`, `TimeoutError`, `NetworkError` | Existing retries, then the step fails |

### 4.2 Four tests per module

1. **Fixture parse.** Real saved pages with exact expected values. This is the pattern in `test_harvest_sources.py` today.
2. **Drift tests.** Each test removes one required element from the fixture and asserts `SourceChangedError`. The list of required elements is tested, not described.
3. **Holdout.** A second real page of each type, not used while writing the parser (an archive deal, a single-year deal), must fill the same fields.
4. **Replay parity, for the move only.** For every landed file of a source, the old and the new parse return equal values. The old parser is imported from a git worktree at the commit before the move. No commit after `cb47f15` touched the four parser modules, so `cb47f15` gives the same result.

For a manual file, the fixture is the tracked file and the drift tests cover each check from section 3.5.

### 4.3 Live check and drop guard

`scripts/verify_websources.py --source openaccessnl --limit 5` fetches a small live sample with the project user agent, parses it, and prints field fill rates and counts next to the reference counts from the last good run. It writes nothing to the database. Run it after a break and at the end of the weekly source wave, as a report.

`run_harvest` has no guard against a run that parses far fewer rows than the last one. Add one. Before a step replaces a table, compare its row count with the previous run's stats in `harvest_runs`. A drop of more than 30 percent fails the step unless the job is started with `--allow-drop`. This is the only check that catches the OA Forward failure mode, where terms disappear while the page still parses.

The guard covers the steps that parse pages built for people or manual files: openaccess.nl (stats keys `publishers` and `deals_parsed`), OA Forward (`agreements`, plus a new key for agreements whose page parsed to at least one condition), people.utwente.nl (`matched`), and Scimago (a new key with the rows per loaded year). A job opts in by naming its count keys, and `run_harvest` compares them with the last successful full run of the same source and institution. A first run passes, and a run with `--limit` neither checks nor counts as the reference. The job's argument parser gains `--allow-drop`, and the failure message names the key, both counts and the flag.

### 4.4 Repair loop

The loop follows the reverse-api-engineer sequence of capture, fix, verify on real data, repeat.

1. The step fails and names the missing element. The new page is already in the landing store.
2. Copy that page into the fixtures and run the drift tests to see which elements changed.
3. Check access first. If the saved body is a challenge or login page, stop. A selector repair cannot fix an access wall.
4. Fix the parser. Confirm each changed expected value against the page by eye, then run the fixture, drift and holdout tests.
5. Run the live check, then the stage with `backend/scripts/source_wave.sh --from <stage>`.

## 5. What the two skill repos contribute

| Tool | What it does | Trial here | The plan takes | The plan leaves |
|---|---|---|---|---|
| [reverse-api-engineer](https://github.com/kalil0321/reverse-api-engineer) | Captures browser traffic and generates a typed client in ten languages through an AI SDK. The skill is capture, client, verify on real data, iterate | Not installed. Its skill asks before installing and needs a model key | The verify-then-iterate loop in 4.4, and the rule that a client is checked against real records before its models are final | Code generation. Its prompt embeds the captured headers, including cookies and tokens, which must not reach a prompt or a fixture |
| [api-anything](https://github.com/goodnight000/api-anything) | CLI, library and MCP server that calls a site's own data requests, learns operations from examples and classifies failures | `npx -y api-anything@0.7.0 capture <url> --outline` ran in 10 seconds. openaccess.nl made 35 requests with no data XHR and returned 372 KB of server-rendered HTML. The Pure portal came back as `blocked` | The failure classes in 4.1, learning from two examples and checking on a holdout, never storing credentials | LLM self-repair and its browser tiers. Repair must be deterministic for values with financial meaning such as caps, and we stop at bot walls |

Neither tool finds work to do on our pages. None of the scraped sites has a hidden JSON endpoint, so the job is deterministic parsing with tests. For a future site the first step is `api-anything capture <url> --outline`. If it shows JSON requests, the harness browser can record them and [site-to-api](https://github.com/jatinag22/site-to-api) turns the HAR into an OpenAPI 3.1 document to implement against.

## 6. Per-source plan

Each part lists what moves, what stays, the steps, the check and the request to send upstream.

### 6.1 openaccess.nl

Today the module fetches the overview, 26 publisher pages and 70 deal pages every week, about 100 requests, and parses them with selectors such as `td.views-field-field-looptijd-deal` and `<p><em><strong>` section markers. The landing store holds 406 stored versions of those pages, including earlier ones. Fix commits touched it on 2026-11-20 and 2026-12-01.

- Moves into `websources.openaccessnl`. The URLs and crawl order from `_body` (lines 408-478) go to `client.py`. `parse_overview`, `parse_publisher_page`, `parse_deal_page` and their helpers (lines 59-296) go to `parse.py`. The extracted fields become `Publisher`, `DealListing` and `Deal` in `models.py`.
- Stays in `harvest/openaccess_nl.py`. `_upsert_publisher`, `_upsert_deal`, `harvest` and the overrides. The curation reasons from `deal_publishers.py` stay, because they are policy.
- `reconcile.py:63` imports `parse_duration` and switches to the module.

The site is Drupal 11 with the core JSON:API module disabled. Enabling it for the deal content types, or adding a REST export to the deals view, is configuration rather than development (inferred from Drupal's capabilities, not confirmed with the site team). That is the cheapest request. The full request lists the `Deal` fields, a `modified` date per deal, stable slugs, a licence for reusing the deal texts (the site states none), and a contact for errors.

Check: the four test kinds, parity over all 406 landed files, and a live check that reports 22 current deals.

### 6.2 OA Forward

Today the module reads a Google Sheets CSV and then one WordPress page per agreement. The page parser depends on `table tr` rows and exact label strings, so a theme change removes the terms without any error.

The site exposes the WordPress REST API, and it was verified today.

- `GET https://oaforward.org/wp-json/wp/v2/pages/1352` returns JSON with `id`, `slug`, `parent`, `modified` and `content.rendered`.
- The existing `parse_agreement_page` returns the same 11 conditions and the same article types on `content.rendered` as on the rendered page.
- `GET /wp-json/wp/v2/pages?parent=724&per_page=100` lists all 1,757 agreement pages in 18 requests.
- The registry row gives the page URL (`Link to agreement page`). Its last path segment is the WordPress slug, and `GET /wp-json/wp/v2/pages?slug=<slug>` returns the same object as the id route. The harvest fetches only the pages of matched agreements (19 today), so one slug request per page replaces one HTML request per page.

Moves into `websources.oaforward`: `parse_us_date`, `parse_registry`, `parse_agreement_page` and the URL knowledge. Stays: `institution_names`, `_publisher_id`, `_store_agreement`, `main`, `is_oaforward_deal`.

Steps: move the parsers unchanged. Switch the page fetch to the REST route by slug. When the REST route answers with an error, an empty list or a body without `content.rendered`, fetch the HTML page instead. Both payloads go through the same `parse_agreement_page`, so the fallback costs one URL and stays. Land the REST JSON under its own entity type (`agreement-json`), so parity runs can tell the two apart. Add fixture tests for both payloads. Run parity over all 57 landed files (19 pages and their earlier versions) and compare REST with HTML on three pages.

The full request to OA Forward asks for three things. Document the REST route as a supported channel. Publish the terms as structured fields instead of an HTML table. Offer a dated export of the index, whose sheet address is hardcoded today.

### 6.3 people.utwente.nl

Today the module posts to an internal JSON-RPC route that returns HTML tiles, parses the tiles, fetches each profile page, parses that, and downloads each photo. No test has covered these parsers since `eaedaed` on 2026-11-19.

The site has an official People Pages API with an OpenAPI document, but it needs a key. Under decision 3 the scrape is the permanent implementation, so it gets the full test set.

- Moves into `websources.peopleutwente`: `parse_tiles`, `parse_profile`, `rpc_search`, `fetch_profile`, `fetch_photo`, `sniff_image`, `portal_uuid` and the URL constants.
- Stays in `harvest/people_utwente.py`: `name_match_tier` and the name keys, `resolve_org_uuids`, `harvest_people_utwente`, `_resolve_author`, `_store_outcome`. Matching people to authors is journal-browser's logic.
- The module stays out of bibliofabric because it is a telephone directory for one institution, not scholarly metadata.

Steps: copy the pages saved during the scan into `tests/fixtures/websources/peopleutwente/`, then write the fixture tests. Move the code. Run the four test kinds, with parity over the saved pages.

The harvest stays unscheduled until the privacy review ends. When it is scheduled, its stage runs after `pure-entities:$code` (section 3.6).

Check: the four test kinds. No stored value changes.

### 6.4 research.utwente.nl and Pure

The portal is public, but it answers every scripted client with a Cloudflare challenge. Plain HTTP, a managed headless browser and donsetch all got it on 2026-12-09. A person's browser passes. The Pure API at `ris.utwente.nl/ws/api/` needs a key, which decision 3 excludes. The public OAI-PMH feed (row 5 of the inventory) stays the channel for works, persons and organisational units.

What the portal path produced, and what is left of it:

| Part | Last result | State on 2026-12-09 |
|---|---|---|
| Organisations feed walk | Run on 2026-10-31. 134 units read, 0 edges added, 0 types updated | Adds nothing, and scripts are blocked |
| Two approved parent edges | Run on 2026-10-31. 2 edges added | Missing from the live database (section 1) |
| Person bindings from browser-saved listings | Run on 2026-10-31. 8 listings, 2,319 bindings | Table empty since the rebuild of 2026-11-06. The listing files are not on this host |

The organisations walk is retired. Its one useful result, the two edges, becomes a tracked file. The person bindings stay as they are for now.

**Org edges as a tracked file**

1. Add `backend/data/org_edges/ut.yaml` with the two edges:

   ```yaml
   # Parent edges for units that the OAI orgunits snapshot lists without a parent.
   # parent_uuid is needed when two org rows share the parent's name.
   - unit: Stochastic Operations Research
     parent: Faculty of Electrical Engineering, Mathematics and Computer Science
     parent_uuid: 9bf432ae-a131-425b-9893-a9c683a565f4
   - unit: Discrete Mathematics and Mathematical Programming
     parent: Faculty of Electrical Engineering, Mathematics and Computer Science
     parent_uuid: 9bf432ae-a131-425b-9893-a9c683a565f4
   ```

2. Replace `jobs/harvest_pure_portal.py` with `jobs/apply_org_edges.py`. It reads the file, builds one curated unit per edge, and calls `apply_portal_tree`. The contract survives: fill only units without a parent, never override an OAI edge, keep the cycle guard, and record provenance in `source_records` under the source `org-edges`.
3. Rename `harvest/pure_portal.py` to `harvest/org_edges.py` and keep only the apply path. Delete `ORGANISATIONS_URL`, `CLASSIFICATION_TYPES`, `classification_to_type`, `parse_portal_feed` and `walk_portal_orgs`. The org type upgrade (lines 270-308) and the successor skip go with them, because only the feed supplied a classification or a successor. `PortalUnit` gets an optional `parent_uuid`, and `apply_portal_tree` uses it when it is set. The loader fails on a unit name that matches no org or more than one. It fails on a parent name that matches no org, and on one that matches more than one org when the file has no `parent_uuid` for it. The faculty in the UT file needs the UUID today, because the OAI snapshot holds two rows with its name (section 1).
4. Move `name_key`, `match_org_name`, `org_bare_key`, `person_name_key` and `person_name_keys` to a new leaf module `harvest/name_keys.py`. `harvest/people_utwente.py:51-52` and `harvest/pure_portal_persons.py:41` import them, so they cannot stay in the renamed module.
5. Add the stage `org-edges:$code` to `backend/scripts/source_wave.sh` (requires `pure-entities:$code`) and to `INST_STEPS` and `INST_DEPS` in `jobs/bootstrap.py`, directly after `pure-entities`. Add the stage to the weekly source list in `services/freshness.py`, which names every stage of the source wave.
6. Tests: rewrite `test_pure_portal_apply_tree_contract` (`test_harvest_sources.py:1163`) so that it builds its units from a YAML fixture. Keep the gap-fill, institute-pin and cycle-guard assertions, and drop the type-upgrade and successor assertions. Delete the walk test (`:1134`) and the fixture `pure_portal_feed.json`. Add a test that the two edges are back after `rebuild_pure_orgs` runs, and one that an ambiguous parent name fails without `parent_uuid`.
7. Frontend and docs. Drop the manual job `harvest_pure_portal` from `frontend/app/data-pipeline/page.tsx:129` and its message keys `harvestPurePortalWhat` and `harvestPurePortalWrites`. Change `purePortalUsedBy` to name `harvest_portal_persons` only (`frontend/messages/en/dataPipeline.json:65`). Keep the entry for `harvest_portal_persons` and `pure_person_orgs` in `table-groups.ts:71`. Drop `harvest_pure_portal.py` from `INSTALL.md:433-434`, `DEPLOYMENT.md:373` and `docs/multi-institute.md:86`.

**Person bindings stay for now**

You asked to hold the decision to remove them (decision 4). Nothing in this plan changes `harvest/pure_portal_persons.py`, `jobs/harvest_portal_persons.py`, the table `pure_person_orgs` or the manual job entry in the frontend.

The bindings are not in use today, and three things would apply again on the day the job runs:

- The table is empty. A run on 2026-10-31 wrote 2,319 bindings, and the persons rebuild of 2026-11-06 deleted them through the foreign key cascade (`harvest/pure/entities.py:346`).
- The input files are not on this host. `jobs/harvest_portal_persons.py` reads `data/portal-persons/*.json`, and the hand-made ORCID file that resolved ten name twins is missing too.
- No wave stage re-applies the bindings, so the next persons rebuild deletes what a manual run wrote.

Putting the bindings back in use has four parts, and none of them is in the stages of section 9: capture the listings again in a browser, move the listing parser to `websources`, add a wave stage after `pure-entities` that re-applies the bindings, and rebuild the ORCID file. Removing them later stays an option.

Check: the two units keep their parent row after a `pure-entities` rebuild, a parent name that matches two orgs is rejected without a UUID, and the backend and frontend suites pass.

### 6.5 Scimago

Scimago has no API, and the site answers scripts with a bot challenge. The data stays a manual download (decision 2). journal-browser already works that way: three compressed exports are tracked in git, a job unpacks them, and the weekly wave loads them. The procedure below moves into DEPLOYMENT.md in stage 6.

**What exists today**

| Piece | Where |
|---|---|
| Tracked exports | `backend/data/scimagojr/export_2022.csv.gz`, `export_2023.csv.gz`, `export_2024.csv.gz` (2.7 to 2.8 MB each) |
| Working copies | `backend/landing/scimagojr/export_<year>.csv` (11 MB each, not in git) |
| Loader | `jobs/ingest_scimagojr.py` unpacks a tracked export when the working copy is missing, then runs `ingest_exports` from `harvest/scimagojr.py` |
| Schedule | Bootstrap step `scimagojr --follow` and the wave stage `scimagojr` (`source_wave.sh:94`). A run loads the three newest years it can find |
| Live data | `scimagojr_metrics` holds 2022, 2023 and 2024, about 30,400 rows per year |

**Procedure for a new year**

1. Open https://www.scimagojr.com/journalrank.php in a normal browser.
2. Pick the year in the selector at the top of the page. A search result's copy of the page shows 2025 as the newest year. The direct link skips the selector, for example `https://www.scimagojr.com/journalrank.php?year=2025&out=xls`.
3. Click "Download journal list in this page". The browser saves a text file. The address says `out=xls`, but the file is not an Excel file.
4. Rename the file to `export_<year>.csv`, with the year you picked in step 2.
5. Check the file before you go on. The first line starts with `Rank;Sourceid;Title;Type;Issn;`. It contains the column `Total Docs. (<year>)` with the year of the file name. It is about 11 MB and about 32,000 lines.
6. Put the file in one or both of two places.
   - To load it on this host now, copy it to `/home/dockeruser/journal-browser/backend/landing/scimagojr/export_<year>.csv` and make it readable by every user (`chmod 644`). The next weekly source wave loads it, or you run `cd backend && uv run python jobs/ingest_scimagojr.py` by hand.
   - To ship it with the repository, compress it and commit the result as `backend/data/scimagojr/export_<year>.csv.gz` (`gzip -9 -k export_<year>.csv`). A fresh install then starts with the new year.
7. Check the result. This query shows the new year with roughly 30,000 rows, and `harvest_runs` has a run with source `scimagojr`.

   ```
   docker exec journal-browser-db-1 psql -U journal -d journalbrowser -Atc \
     "select year, count(*) from scimagojr_metrics group by 1 order by 1"
   ```

**Required format**

- Plain text, semicolon-separated, fields quoted with `"`, stored as 8-bit text that the loader reads as latin-1. Do not re-save it from Excel or a text editor, which changes the separators or the encoding.
- The first line is the header. These columns are required: `Rank`, `Sourceid`, `Title`, `Issn`, `SJR`, `SJR Best Quartile`, `H index`.
- Numbers use decimal commas, one cell can hold several ISSNs, and `-` in the quartile column means no quartile. The loader handles all three.
- None of the three tracked exports has a preamble line. The loader skips any line before the header.

Read the notice at https://www.scimagojr.com/legal-notice.php once in your browser. This host cannot reach it, and two search results describe the data as CC BY-NC-SA.

**Code changes in stage 6**

- `parse_export`, `issn_candidates` and `metric_values` move to `websources/scimago/`, and `ingest_exports` calls the module.
- The loader fails when the header has no `Total Docs. (<year>)` column for the year in the file name. A file named for the wrong year is then rejected instead of mislabelling a year of metrics. Test it on the three tracked exports and on one with a wrong name.
- The module docstring names a `fetch_step.py` that does not exist and a two-line preamble that the tracked exports do not have. Rewrite it to point at the procedure.
- DEPLOYMENT.md gets the procedure under "Manual and repair jobs". It has one sentence on the topic today (line 281).

Check: the loader tests on the three tracked exports, and a wrongly named file is rejected.

### 6.6 OpenAIRE funding streams

`harvest/funders.py:311-331` calls an undocumented portal endpoint that caps the result at ten streams per funder. The official call below returned 100 streams for NWO on 2026-12-09, with the same top count of 151. Stage 5 switches to it and keeps the top ten by count in the store step, so the page does not change. The call goes through bibliofabric's `projects.facets`, so the AGENTS.md rule holds, and the `httpx` import leaves `funders.py` if nothing else uses it.

```python
await client.projects.facets(
    "funding.level0.id",
    filters={"funding.funder.shortname": code},
    page_size=1,
)
```

The facet keys have the form `nwo_________::NWO::Open competitie 2000 MaGW`, which is the `level0_id` that `openaire_funder_streams` stores today. The funder id is the key up to the last `::`, as in the current code, and the stream name is the part after it. On 2026-12-09 the stored names equal that suffix for NWO. The facet `funding.level0.name` does not exist. Equal counts sort by `level0_id`, so the top ten is stable from run to run. The before-and-after check compares the sets per funder and allows a different member only at a tie on the tenth count.

The first defect in section 1 is fixed in the same file at line 265, and in `openaire.py:131`.

### 6.7 Small fixes in place

- DB-IP stays in `jobs/enrich_usage_geo.py`. Fix the host and add a test that pins the URL template. The job stays manual (it is in the manual jobs table of DEPLOYMENT.md and in no wave).
- ECB rates. A new job `jobs/fetch_ecb_rates.py` downloads `eurofxref-hist.zip` through `download_to_landing` (source `ecb`, about 645 KB). It runs as the stage `ecb-rates`, first in the global part of `backend/scripts/source_wave.sh`, because `refresh_apcs` (through the `openapc` and `doaj` stages) converts prices. It gets an entry in `services/freshness.py` and a bootstrap step before the global journal steps. `currency.py` reads the newest landed zip with `CurrencyConverter(currency_file=...)` and falls back to the bundled table when no zip is landed, so a fresh install and the tests work offline. Test both paths with a small zip fixture.
- The embedding model. `fastembed` has no revision argument: it asks the Hub for the newest commit of `Qdrant/bge-small-en-v1.5-onnx-Q` at download time. Pin it by downloading a fixed commit with `huggingface_hub.snapshot_download(repo_id, revision=<sha>)` in `backend/Dockerfile` and loading it with `TextEmbedding(model_name=..., specific_model_path=...)` in both places that build the model (`services/embeddings.py:35`, `jobs/embed_journals.py:355`). The sha is the commit the current image downloaded, which the build log or the cache folder `snapshots/<sha>` shows. Same vectors before and after is the check.

## 7. Library backlog in bibliofabric

These items keep the AGENTS.md rule honest. None is needed for stages 0 to 7 of section 9. You put them in scope on 2026-12-09, except the LTWA loader (decision 5), and approved PyPI releases from the session. `docs/plans/implementation-2026-12.md` schedules them with two releases, 0.14.0 for the filter names and 0.15.0 for the OpenAPC and JCT clients.

| Item | Why | When |
|---|---|---|
| OpenAIRE filter aliases in `ProjectsFilters` and `ResearchProductsFilters` (`packages/bibliofabric/src/bibliofabric/openaire/filters.py`, lines 187 to 213 in 0.13.0) | journal-browser passes the new names as plain dicts in stage 0. The library models should carry them. Add a check against `<endpoint>?filter=help`, and update the OpenAIRE spec of `bibliofabric-monitor` (`specs/openaire.py:777` still names `funder_short_name`), so the monitor reports the next rename | Soon. After the release, journal-browser bumps the pin and replaces the two dicts with the models |
| OpenAPC release client | The harvest reads five CSVs from a `master` branch. Versioned Zenodo releases exist (v5.17.1 on 2026-12-08, record 24979400) | Hardening |
| JCT client | The index and sheets are a documented CC0 export, and the site documents JSON routes | Hardening |
| DOAJ download through `DoajClient.journals.download_csv()` | The method exists in the library | Small |
| Jisc OPF transport swap | `harvest/jisc_opf.py` sends raw httpx to the endpoint that `bibliofabric.openpolicyfinder` wraps | Optional |
| OAI-PMH re-base of `harvest/pure/transport.py` | The transport works. The library has an OAI-PMH resource | Optional, last |
| LTWA CSV loader | The CSV is 143 entries behind the HTML walk | Only if the walk breaks |

## 8. Requirements for an API proposal

Use one template for every source that has no public API. The first two items come from the module, so a proposal is written from code that runs.

1. **Entities and fields.** The module's models, with required fields marked.
2. **Our use.** Request volume per run and per week, the schedule, and who sees the result. openaccess.nl is about 100 pages a week, JCT up to 547 files per run.
3. **Identification and change.** Stable ids, a `modified` date per record, and notice before a field disappears.
4. **Formats.** JSON with an OpenAPI document, CSV for bulk, UTF-8, ISO 8601 dates.
5. **Versioning.** The version in the URL or the date in the dump name, and a changelog.
6. **Access.** No key, documented rate limits, and a bulk export. No bot challenge on the API host.
7. **Licence and attribution.** An explicit licence for reuse and the attribution line they want.
8. **Contact.** A named person and a way to report errors. We found a wrong sheet in JCT and a stale CSV at ISSN and had no channel for either.
9. **Their benefit.** One paragraph. The library community gets the same numbers as the site, the site carries less scraped traffic, and other universities can build on it.

The checklist follows the qualities of a good open data API published by [data.govt.nz](https://data.govt.nz/catalogue-guide/releasing-data-on-data-govt-nz/qualities-of-a-good-open-data-api).

Who to ask, per source:

| Source | Operator | Cheapest request |
|---|---|---|
| openaccess.nl | An editorial team with the UKB working group on open access as its steering board. The deal pages describe agreements between SURF and a publisher | Enable the Drupal JSON:API module for the deal content types, or add a REST export to the deals view |
| OA Forward | The registry working group of ESAC, which now runs under Moving OA Forward | Document the WordPress REST route as supported and keep the index export stable |
| JCT | cOAlition S, built by Cottage Labs | A versioned dump and a fix for the Emerald sheet |
| LTWA | ISSN International Centre | Keep the CSV current and add a last-modified date |
| Scimago | SCImago, based on Scopus data | A download address without a bot challenge, and a licence statement |
| People Pages and Pure | M&C Online Media and the UT Pure administrators | Nothing now. Decision 3 excludes keys. A later proposal would ask for public access without a key |

The OpenAccess.nl strategy for 2026, published by UKB, does not mention an API or machine-readable data. In the OA Forward focus session of February 2026 the working group called deals that are open and machine-readable by default too big a job for now. The same session announced that the Excel download of the registry now includes all fields.

## 9. Order of work

| Stage | Work | Check |
|---|---|---|
| 0 | Hotfixes. OpenAIRE filter names in two places, DB-IP host, ECB zip with its wave stage. The two org edges were already re-applied with the insert in section 1 on 2026-12-09 | One test per fix. The nightly stage passes again. The two units have a parent row |
| 1 | Org edges as a tracked file and a wave stage, with the parent pinned by UUID. Portal walk removed | The edges survive a `pure-entities` rebuild. Backend and frontend suites pass |
| 2 | `websources` package, contract and the openaccess.nl move. The drop guard of section 4.3 in `run_harvest` and `scripts/verify_websources.py`. Stub subpackages for `oaforward`, `peopleutwente` and `scimago`, so the import-linter contracts list all four once | Four test kinds, parity over 406 landed files, live check, then the wave stage |
| 3 | OA Forward on the REST route | Parity over 57 landed files, REST equals HTML on three pages |
| 4 | people.utwente.nl move | New fixture tests written before the move and green after it |
| 5 | OpenAIRE funding streams through the official facets | The top ten streams by count are equal for every funder, before and after |
| 6 | Scimago. Loader in `websources.scimago`, year check, docstring, procedure in DEPLOYMENT.md | Loader tests on the three tracked exports. A wrongly named file is rejected. The 2025 export can arrive later, because the code does not depend on it |
| 7 | Model pin in the Dockerfile and both model loaders | The image builds, the embedding warm-up is unchanged, and one query embeds to the same vector as before |

Stage 0 should land before the source wave of Sunday 2026-12-13, which is when the UT OpenAIRE stage starts to fail. Stage 1 should land before the same wave, or the insert in section 1 has to be repeated after it. Stages 2 to 5 must leave every stored value as it is, and parity is the check for each.

## 10. Decisions

| # | Decision | By |
|---|---|---|
| 1 | Page-scrape modules live in `websources` in this repository, not in bibliofabric | You |
| 2 | Scimago stays a manual download, with the procedure in section 6.5 | You |
| 3 | Public data only. No source that needs a private key is implemented | You |
| 4 | The Pure portal person bindings stay for now. The decision to remove them is deferred (section 6.4) | You |
| 5 | LTWA stays on the HTML walk. No CSV loader is added | Me |
| 6 | Hand-written API clients and export hardening are separate work in the bibliofabric repository, not part of stages 0 to 7. You put that work in scope of the same session on 2026-12-09 | Me, then you |

The reasons for the last two:

- **LTWA.** The walk is current and healthy. The CSV is 143 entries behind, which makes it a poor fallback.
- **Library backlog.** The Jisc swap and the OAI-PMH re-base change code that works today, so each is checked by comparing stored rows before and after the change.

Decision 4 was my proposal to remove the bindings. You asked to keep them for now, so the removal is deferred. Section 6.4 lists what the bindings need to become useful again.

## 11. Evidence and limits

Verified by running code or requests on 2026-12-09:

- Every scraper against its live site, with the project's parsers. openaccess.nl, JCT, OA Forward, people.utwente.nl and OAI-PMH all parse. The Pure portal is blocked.
- The WordPress REST route for OA Forward, on one page, with an equality check against the HTML parse.
- The Pure API on three routes and the People Pages OpenAPI document. Both need a key, so neither is used.
- The OpenAIRE facet call through bibliofabric 0.13.0, the ECB zip in `CurrencyConverter`, the LTWA CSV and the OpenAPC Zenodo release.
- The live database for landed files and run history, with SELECT only. This covers the missing org edges, the empty `pure_person_orgs`, the two rebuild functions that cascade into them (`harvest/pure/entities.py:246` and `:346`), and the second org row that carries the faculty's name.
- A dry run of `harvest_pure_portal.py` with the two curated parents, on the live database through the compose bootstrap image. The run rolled back, and `harvest_runs` and the `pure-portal` rows of `source_records` were unchanged afterwards.
- The Scimago export format on the three tracked files. Each starts with the header row, and each header carries `Total Docs. (<year>)` with the year of its file name.

Not verified:

- The Scimago site itself. It answers this host with a bot challenge. The year selector, the download link text and 2025 as the newest year come from a search result's copy of the page.
- Live calls to Open Policy Finder. The trial had no key.
- Whether the JSON:API module on openaccess.nl can be enabled without development work.

The trials used scripted clients from this host, including a managed headless browser. A person's regular browser passes, which is what the Scimago procedure relies on.

The scout reports, saved responses and trial scripts were in `/tmp/jb-websources/`, which does not survive a reboot. On 2026-12-09 the folder was copied to `.audit/2026-12-09-websources/` (gitignored, 305 MB). The people.utwente.nl pages saved there are the fixtures for stage 4.
