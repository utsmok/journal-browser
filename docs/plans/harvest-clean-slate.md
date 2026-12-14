# Harvest layer: stage catalogue and clean-slate fixes (2026-12-13)

This document catalogues every stage of the two harvest waves: the weekly source wave (Sunday 22:00 UTC) and the nightly refresh wave (01:30 UTC). The stage graph, with its dependencies, resource groups and minute estimates, lives in `backend/jobs/wave_dag.py`; `backend/scripts/source_wave.sh` and `backend/scripts/refresh_wave.sh` run it. DEPLOYMENT.md under "What the harvests build" stays the operator reference for what each harvest is for; this page adds the input, external source, kind, writes and change rate of every stage. The second half lists the issues the 2026-12-13 stage scans found, their fix status, and the concurrency rules the waves rely on.

Per-institution stages appear once as `pure:<code>` and similar names; the wave instantiates them for every hosted institution. The source wave runs 25 global stages plus 13 stages per institution, and the refresh wave runs 25 stages. `pure harvest` means a stage stores only its own payloads, `derivation` means it reads only stored data, and `harvest + join` means it combines API data with other stages' tables.

## Stage catalogue

### Deals and reference sources

| Stage | Input | External source | Kind | Writes | Change rate and cadence |
| --- | --- | --- | --- | --- | --- |
| `ecb-rates` (source) | Nothing stored; a plain download | ECB euro reference rates zip | pure harvest | Landing zip, `raw_files`, `harvest_runs` | ECB republishes each working day; weekly is ample because readers use only the Jan-1 rate. |
| `deals-openaccess-nl` (source) | Nothing before the crawl; `manual_overrides` during processing | openaccess.nl pages, about 140 per run | pure harvest | `publishers`, `deals`, `source_records`, landing, `harvest_runs` | Deal facts change on signature or renewal; weekly crawl is generous. |
| `deals-jct` (source) | `deals`, `deal_journals`, `manual_overrides`; `journals` and `issn_map` for sheet judging | JCT index CSV plus about 547 agreement sheets | harvest + join | `deals`, `deal_journals`, `deal_institutions`, `institutions`, `publishers`, `source_records`, landing, `harvest_runs` | Sheets change occasionally; weekly full fetch costs about 548 requests even in a quiet week (E4). |
| `deals-oaforward` (source) | `institutions`, `deals`, `deal_institutions`, `manual_overrides`; one ROR lookup per hosted institution | oaforward.org registry sheet and agreement pages | harvest + join | `deals`, `deal_institutions`, `publishers`, `source_records`, landing, `harvest_runs` | Registry rows and terms change rarely; weekly fits. |
| `deals-reconcile` (source) | `deals`, `deal_journals`, `deal_institutions`, `publishers`, `manual_overrides`; `journals` and `issn_map` for coverage | none | derivation | `deals`, `deal_journals`, `deal_institutions`, `manual_overrides`, `journal_flags` | Changes only with its inputs; weekly after the deal stages is right. |
| `deals-issn-l` (source) | `deal_journals` rows with NULL `issn_l`; `issn_map` from `journals` | none | derivation | `deal_journals`, `deals` | Only NULL rows; on a settled database it re-asserts the same flags. |
| `deals-issn-portal` (source) | Still-flagged `deal_journals` from `deals-issn-l`; `issn_map`, `journals` for the corpus test | ISSN Portal JSON-LD records | harvest + join | `issn_map` (insert only), `deal_journals`, `source_records`, `harvest_runs` | Portal is static per ISSN; self-gating, zero calls when nothing is flagged (E10). |
| `openapc` (source) | `issn_map`, `institutions`, `source_records` for provenance | Zenodo OpenAPC release archive, pinned version | harvest + join | `journal_apc_aggregates`, `apc_evidence` (full replace), `journals` APC columns, `source_records`, landing, `harvest_runs` | Release-driven, months apart; weekly re-download buys nothing (E3). |
| `jisc` (source) | Nothing stored; skips cleanly without an API key | Jisc Open Policy Finder API, six item types | pure harvest | `source_records`, `harvest_runs`, `harvest_state` | Records change slowly; weekly full sweep is the current contract. |
| `jisc-normalize` (source) | Stored `jisc_opf` payloads; `issn_map` and `journals` for matching | none | derivation | Six `jisc_*` tables, `journals.jisc_*`, `harvest_runs` | Tracks the jisc sweep; the local recompute is cheap. |
| `hijacked-journals` (source) | None; full replace | Retraction Watch hijacked journal checker sheet | pure harvest | `hijacked_journal_entries`, landing, `raw_files`, `harvest_runs` | Watchlist grows in bursts; weekly is a sane cadence. |
| `doaj-withdrawals` (source) | None; full replace | DOAJ change log workbooks, current plus frozen 2014 to 2024 | pure harvest | `doaj_withdrawals`, landing, `raw_files`, `harvest_runs` | Current log grows; the historical workbook is frozen (E5). |
| `resume_paused` (refresh) | Paused `harvest_state` rows with registered commands; `journals.ingest_seq` watermarks | None of its own; child jobs call their APIs | derivation | `harvest_state` plus everything its child jobs write | Runs when a stage paused on the OpenAlex budget; nightly first, no-op otherwise (E9). |

### Journals

| Stage | Input | External source | Kind | Writes | Change rate and cadence |
| --- | --- | --- | --- | --- | --- |
| `journals` (source) | `deal_journals` ISSNs; the `journals` stale slice; `publishers`; ECB zip for price conversion | OpenAlex sources payloads | harvest + join | `journals`, `issn_map`, `source_records`, `harvest_runs` | Counts change continuously upstream; the 25k stale slice rotates 178k journals in about seven weeks. |
| `scimagojr` (source) | Yearly exports under `landing/scimagojr/`; `journals`, `issn_map` | None; updates are a manual download | harvest + join | `scimagojr_metrics`, `journals.in_scimago`, `journals.latest_quartile`, `source_records`, `harvest_runs` | One export per year, static within the year; the weekly full run rewrites the same values. |
| `doaj` (source) | `journals` batch columns for matching and stamping | DOAJ full journal CSV | harvest + join | `journals.doaj_*` plus APC refresh, landing, `raw_files`, `harvest_runs` | DOAJ changes continuously; weekly fits the register, single rows change less (E2). |
| `venue-fusion` (source) | `journals.doaj_*` and `harvested_at`; newest stored OpenAlex sources payloads from `journals` | none | derivation | `journals.fused_*` under the lock per batch | Changes only when its inputs change; inherits the weekly stamp churn today. |
| `ai-policies` (source) | `journals.homepage_url`, `doaj_homepage_url`, `publisher_id`; `ai_policies.fetched_at` TTL | Per host: robots.txt, TDMRep file, homepage, ai.txt | harvest + join | `publishers.platform_host`, `ai_policies`, `harvest_runs` | Policy files change slowly; 28-day cycle over about 23k hosts. |
| `preservation` (source) | `journals` universe, `doaj_persistence`, `issn_map`, stored Crossref work payloads | Portico e-journals holdings workbook | harvest + join | `journal_archives`, landing, `raw_files`, `harvest_runs` | Holdings change on month scales; the weekly rebuild is generous but cheap. |
| `wikidata-journals` (source) | `journals` pool with NULL `homepage_url` or `language` | Wikidata SPARQL (WDQS) | harvest + join | `journals.homepage_url`, `journals.language` (NULL fill only), `source_records`, `harvest_runs` | Coverage accumulates slowly; 15k journals per week cycles the pool in about twelve weeks. |
| `crossref-journals` (source) | Deal journals from `deals-reconcile`; vouched flags from `scimagojr`, `doaj`, `journals` | Crossref journals endpoint, one call per journal | harvest + join | `journals.crossref_*`, `source_records`, `harvest_runs` | Deposit volumes move monthly; 1,500 per week is slow (cycle size awaits a user decision). |
| `channel-levels` (source) | `issn_map`, `journals` | JUFO massa dump; Norwegian HK-dir kanalregister | harvest + join | `journals.jufo_*`, `journals.hkdir_*` (full replace), landing, `raw_files`, `harvest_runs` | Registers change a few times a year; the weekly re-download is far above that. |
| `ltwa-abbrevs` (source) | `journals.title` and `short_title`; LTWA table cache under 24 h | ISSN Portal LTWA word table | harvest + join | `journals.short_title`, `source_records`, `harvest_runs` | The table is nearly static; titles change rarely, so the weekly walk buys little. |
| `harvest_oa_colors` (refresh) | `openalex_works` store from `build_openalex_works`; `journals.oa_status_observed` | none | derivation | `journals.oa_status_observed`, `harvest_runs` | The observed mix changes as works land; re-derivation now follows the store (C5). |
| `build-journal-integrity` (refresh) | `work_retractions`; `openalex_works`; stored author `counts_by_year`; the weekly watchlist tables; `journals` | none | derivation | `journal_integrity` | Retractions accumulate daily; the nightly rebuild is right, watchlists land weekly. |
| `harvest_publishers` (refresh) | Stored sources payloads' `host_organization` from `journals`; `publishers` names | OpenAlex publishers batches, credit-priced, budget-gated | harvest + join | `openalex_publishers`, `journals.publisher_canonical`, `harvest_runs` | Lineage changes rarely; a 30-day cache TTL is right. |
| `harvest_publisher_ror` (refresh) | `publishers` rows with NULL `ror_id`; `openalex_publishers` canonical ids | OpenAlex publishers payloads; ROR API | harvest + join | `publishers.ror_*` columns | ROR records drift slowly; NULL rows gap-fill, stale rows re-check after 30 days. |
| `harvest_journal_host_types` (refresh) | Works-referenced journals with no host columns; stored sources payload; `publishers.ror_types` | OpenAlex, budget-gated | harvest + join | `journals` host columns, `harvest_runs` | The pool shrinks as publishers link; it runs after `harvest_publisher_ror` for that reason. |
| `embed_journals` (refresh) | `journals` text columns and embedding hash; top-cited titles from `source_records` | none; embeddings run locally | derivation | `journals.embedding` | Rows re-embed only when their text hash changes; stamp-followed. |

### Works

| Stage | Input | External source | Kind | Writes | Change rate and cadence |
| --- | --- | --- | --- | --- | --- |
| `pure:<code>` (source) | `institutions` row: OAI base URL and data window | Institution OAI-PMH endpoint | pure harvest | `works`, `source_records`, `harvest_runs` | Deposits change weekly in recent years; weekly current-year harvest, retirement unscheduled (C3). |
| `pure-cerif:<code>` (source) | `institutions.pure_oai_base_url`; `works` rows from `pure:<code>` for the backfill | Same OAI endpoint, CERIF openaire set | harvest + join | `source_records`, `works.cerif_*`, `work_pure_authors`, `harvest_runs` | CERIF records change rarely; the weekly walk covers the full set (E6). |
| `pure-entities:<code>` (source) | `institutions` row; stored `pure` publication payloads after the sweep | Same OAI endpoint, orgunit and person sets | harvest + join | `pure_orgs`, `pure_org_parents`, `pure_persons` (full replace), `source_records`, `harvest_runs` | Org tree and roster change slowly; the weekly full rebuild is adequate. |
| `org-edges:<code>` (source) | Tracked `backend/data/org_edges/<code>.yaml`; `pure_orgs`, `pure_persons` | none | derivation | `pure_org_parents` (inserts only), `source_records`, `harvest_runs` | Static input; fills only parentless orgs after `pure-entities:<code>` deletes the table. |
| `enrich:<code>` (source) | `works` rows and `work_identity` from earlier runs; `journals`, `issn_map` | OpenAlex singletons, free; Crossref batch by DOI | harvest + join | `works.oa_status`, `works.journal_issn_l`, `source_records`, `work_identity`, `harvest_runs` | Source mapping drifts slowly; the selection is unresolved DOIs, so converged runs are near-empty. |
| `enrich-datacite:<code>` (source) | `works` and `work_identity` DOIs that all three rungs miss | doi.org registration-agency route; DataCite records | harvest + join | `work_identity`, `works.work_type`, `works.publisher` (NULL fill), `source_records`, `harvest_runs` | Static per DOI once answered; converges to a no-op. |
| `preprints:<code>` (source) | `works` without DOIs (or bioRxiv DOIs) minus known identities | arXiv Atom API; bioRxiv and medRxiv APIs | harvest + join | `work_identity`, `source_records` on match, `harvest_runs` | Static per work once answered; 1,000 per run drains the backlog over weeks. |
| `research-outputs:<code>` (source) | `authors` ORCIDs from the nightly roster; institution name | DataCite search; Zenodo records search | harvest + join | `research_outputs`, `research_output_authors`, `source_records`, `harvest_runs` | New deposits appear weekly; the full re-scan to the caps mostly re-reads. |
| `openaire:<code>` (source) | `institutions.openaire_org_id`; the `works` DOI map from `pure:<code>` | OpenAIRE Graph API, org-filtered products | harvest + join | `source_records`, `work_identity` (insert only), `harvest_runs` | Usage counts change constantly, so payloads re-store; identities are static. |
| `openaire-facts:<code>` (source) | `work_identity` (openaire, confirmed); latest stored OpenAIRE payloads from `openaire:<code>` | none | derivation | `openaire_work_facts` | Changes only with its input payloads; rerunning right after `openaire:<code>` is exactly right. |
| `work-fulltext` (source) | `works.doi_normalized` across institutions, minus checks inside the 90-day TTL | Europe PMC search API | pure harvest | `work_fulltext_links`, `source_records`, `harvest_runs` | PubMed indexing changes slowly; 10k per week against the 90-day TTL. |
| `flags` (source) | `journals.counts_by_year` and `ingest_seq` from `journals` | none | derivation | `journals.last_active_year`, `journals.works_2020_plus` | Derived, so it changes only when the journals counts change; weekly after `journals` is right. |
| `stats:<code>` (source) | `institutions`; `journals` id map; `works`; `journal_flags`, deals, `openaire_work_facts` | OpenAlex works listing, credit-priced, budget-gated | harvest + join | `source_records` (works_stats), `institution_works_stats`, `institution_trends`, `journal_flags` | Aggregates rarely change while citation counts do; the weekly listing feeds the projection (C2). Runs before `author-sweep:<code>` so it gets the day's OpenAlex credits first. |
| `prune-source-records` (source) | `source_records` and `harvest_runs` for version comparison | none | derivation | `source_records` deletes only | Driven by the re-storing stages above; weekly at wave end matches the churn. |
| `harvest_stats` (refresh) | Removed from the nightly wave 2026-12-14 | none | none | none | Citation counts may lag a week, so the weekly `stats:<code>` listing is the only stats refresh. |
| `build_openalex_works` (refresh) | Newest stored `works_stats` payloads from `stats` and `author-sweep`; `journals` map; prior store rows | none | derivation | `openalex_works`, `openalex_work_authors` (full replace), `journals.language`, `works.oa_status` | Changes only when payloads change; nightly is cheap and picks up the weekly listing the next night. |
| `backfill_parts` (refresh) | `openalex_works` rows with an unchecked DOI or parent lists, from `build_openalex_works` | OpenAlex singletons, free | pure harvest | `openalex_works` part columns, `openalex_work_parents` | Parent facts are stable; checked rows skip forever, so the pass converges to a no-op. |
| `harvest_work_citations` (refresh) | `works` DOIs minus store coverage, minus the 30-day TTL | OpenCitations Index API | pure harvest | `work_citation_counts`, `source_records`, `harvest_runs` | Counts grow over months; the 30-day TTL is generous and the eligible set is small. |
| `harvest_work_retractions` (refresh) | `openalex_works.is_retracted` rows minus the 30-day TTL | Crossref works records per flagged DOI | pure harvest | `work_retractions`, `source_records`, `harvest_runs` | Flags arrive suddenly; rechecking the small flagged set every 30 days is cheap. |
| `harvest_scholix` (refresh) | `works` DOIs due by the 365-day TTL; `authors` ORCIDs | Scholexplorer link API | pure harvest | `research_outputs`, `work_research_links`, `research_output_authors`, `works.scholix_checked_at`, `source_records`, `harvest_runs` | Links accrue as datasets are deposited; 1,500 works per institution per night. |

### Authors

| Stage | Input | External source | Kind | Writes | Change rate and cadence |
| --- | --- | --- | --- | --- | --- |
| `author-sweep:<code>` (source) | `works`, `work_pure_authors`, `pure_persons`, org tree, stored payloads; needs `enrich:<code>`, runs after `pure-cerif:<code>`, `org-edges:<code>`, `openaire:<code>`, `stats:<code>` | OpenAlex author singletons, free; priced works listings, budget-gated | harvest + join | `source_records` (authors, works_stats), `author_identities`, `openalex_works` rebuild, `journals.language`, `works.oa_status` | Profiles and citations change continuously; a 14,000-author slice, least recently swept first, covers everyone across weeks (E13). |
| `openaire-persons:<code>` (source) | `authors.orcid` and `author_orcid_records`, the previous night's roster | OpenAIRE persons by ORCID | pure harvest | `openaire_persons`, `source_records`, `harvest_runs` | Person records drift slowly; a 30-day TTL re-reads each ORCID monthly. |
| `backfill_pure_authors` (refresh) | Stored CERIF publication payloads from `pure-cerif:<code>`; `works` guard | none | derivation | `work_pure_authors` | Changes only with weekly Pure records; the nightly run is watermarked and commits per slice (E6, E7). |
| `harvest_author_orcid` (refresh) | `authors` roster, `author_orcid_records` TTL state, `works` DOIs, `author_identities` | ORCID public API: works, employments, search | pure harvest | `author_orcid_works`, `author_orcid_employments`, `author_orcid_records`, `author_orcid_candidates`, `source_records`, `harvest_runs` | Researchers edit ORCID records slowly; a 30-day TTL applies and new roster members go first. |
| `resolve_author_ids` (refresh) | `openalex_works`, `work_pure_authors`, `pure_persons`, org tree, ORCID evidence, all rebuilt earlier tonight | none | derivation | `author_identities` upsert | Verdicts change only when evidence changes; nightly matches the three input rebuilds. |
| `ingest_authors` (refresh) | `author_identities` from `resolve_author_ids`; `pure_persons`, edges, org tree, Crossref payloads | none | derivation | `authors`, `author_works` (full replace), `harvest_runs` | Changes only with its inputs, which rebuild nightly; the full recompute matches. |

### Funders and collaboration

| Stage | Input | External source | Kind | Writes | Change rate and cadence |
| --- | --- | --- | --- | --- | --- |
| `harvest_work_funders` (refresh) | `works` DOIs due by the 30-day TTL | OpenAlex work singletons, free | pure harvest | `work_funders`, `works.funders_checked_at`, `source_records`, `harvest_runs` | Inline awards change rarely; the TTL picks up late edits and the nightly run mostly no-ops. |
| `harvest_funder_awards` (refresh) | Funder and award pairs from `work_funders` due by the 90-day TTL | OpenAlex award matching, priced, budget-gated; singletons free | pure harvest | `funder_awards`, `source_records`, `harvest_runs` | Award metadata is corrected occasionally; the 90-day refresh fits (C1). |
| `harvest_openalex_funders` (refresh) | Distinct funder ids from `work_funders` minus stored ones | OpenAlex funder singletons | pure harvest | `openalex_funders`, `funder_links` under the lock | Funder canon rows are stable; gap-fill only, so counts go stale until a manual `--refresh`. |
| `harvest_openaire_funders` (refresh) | Curated code list (NWO, EC, WT, NSF); the canon tables for the link rebuild | OpenAIRE projects search | pure harvest | `openaire_funders`, `openaire_funder_streams` (full replace), `funder_links` under the lock | The curated canon changes slowly; the nightly full pull is more than it needs. |
| `derive_work_partners` (refresh) | Newest stored work payloads from `enrich:<code>`, `openaire:<code>`, `harvest_work_funders`, joined via `work_identity` | none | derivation | `work_partners`, `partner_institutions` stubs and rollups | Changes with identities and payload refreshes; the nightly rebuild is idempotent. |
| `derive_funder_aliases` (refresh) | `openaire_work_facts.projects`; `work_funders`; `openalex_funders` names | none | derivation | `funder_aliases` (full delete and insert) | Changes only with its inputs; nightly is cheap SQL. |
| `harvest_ror` (refresh) | `partner_institutions` stubs and records older than 30 days | ROR API; ROR Zenodo data dump, deduped per release | harvest + join | `partner_institutions`, landing dump, `raw_files`, `harvest_runs` | ROR publishes monthly; the 30-day TTL and release dedupe match exactly. |
| `funder-ror-map` (refresh) | Newest stored ROR dump from `raw_files` | Zenodo dump download only when a new release exists | harvest + join | `funder_ror_map` (full replace), NULL-fill of `jisc_funders.ror` and `openalex_funders.ror`, `funder_links` under the lock | The mapping changes with the monthly dump; the rebuild is release-gated (E8). |

## Issues found and their status

The register comes from the 2026-12-13 stage scans. `fixed` means the code now handles it.

| ID | Issue | Status |
| --- | --- | --- |
| L1 | `channel-levels` rewrote every `journals` row without `journals_write_lock` | fixed |
| L2 | `harvest_publishers` wrote `journals.publisher_canonical` without the lock | fixed |
| L3 | `harvest_oa_colors` wrote `journals.oa_status_observed` without the lock | fixed |
| L4 | `jisc-normalize` wrote `journals.jisc_*` without the lock | fixed |
| L5 | `build-journal-integrity` held the journals lock across its whole build without writing journals rows | fixed |
| L6 | Three stages delete-all and rebuild `funder_links` and could interleave destructively | fixed |
| O1 | Nine stages, among them `venue-fusion` and the three funder rebuilders, recorded no `harvest_runs` row and no epoch bump | fixed |
| O2 | `build_openalex_works` and the nightly `resolve_author_ids` commit wrote served data without an epoch bump | fixed |
| C1 | `harvest_funder_awards` re-stamped pairs the budget gate never attempted, hiding them for 90 days | fixed |
| C2 | A budget stop mid-listing still full-replaces the stats aggregate tables and closes the run as completed | fixed: the run closes failed and the aggregates keep their previous values |
| C3 | Weekly `pure` harvest covers the current year only and never retires deleted records | fixed: weekly `--full-sweep` over the data window with guarded, year-scoped retirement |
| C4 | `jisc_funders.ror` had two owners with opposite overwrite rules | fixed |
| C5 | `harvest_oa_colors` never re-derived a set color | fixed |
| C6 | Nightly `backfill_pure_authors` and `ingest_authors` covered only the home institution while the resolver covers all | fixed |
| C7 | An author sweep without an OpenAlex key raised mid-stage after the gather had run | fixed |
| E1 | Work payloads get fetched and stored twice: `enrich`, `stats:<code>` and `harvest_work_funders` re-GET what is stored | fixed: `enrich` and `harvest_work_funders` reuse a stored payload up to 7 days old |
| E2 | `doaj` and the `journals` stale slice rewrite every matched row weekly, forcing `venue-fusion` to re-fuse | fixed: both compare against the stored row and stamp only real changes; a counts-only OpenAlex change still re-fuses |
| E3 | `openapc` re-downloads its pinned Zenodo release weekly and holds the journals lock for a full APC refresh | fixed: an already-landed pinned release skips the download and the rebuild |
| E4 | `deals-jct` fetches about 548 sheets weekly regardless of change | fixed: a sheet is re-fetched only when its index row (with `Last Reviewed`) changed or the stored copy is 90 days old |
| E5 | `doaj-withdrawals` re-downloads a frozen workbook weekly | fixed: the frozen workbook is read from the landing store, and an unchanged current log skips the rebuild |
| E6 | `pure-cerif:<code>` and `backfill_pure_authors` both rewrote `work_pure_authors` | fixed |
| E7 | `backfill_pure_authors` re-parsed everything nightly in one transaction | fixed |
| E8 | `funder-ror-map` re-parsed an unchanged ROR dump nightly | fixed |
| E9 | `resume_paused` ran all followers whenever anything was paused | fixed: only followers whose watermark lags `journals.ingest_seq` run |
| E10 | `deals-issn-portal` re-asked non-corpus ISSNs weekly | fixed: a stored Portal verdict under 90 days is reused |
| E11 | `channel-levels` landing files were never registered in `raw_files` | fixed |
| E12 | `harvest_publisher_ror` and `harvest_journal_host_types` made priced OpenAlex calls without the budget gate | fixed |
| E13 | `author-sweep:<code>` picked its slice by UTC day and recorded no per-author progress, so a stopped sweep restarted from its first batch | fixed: each batch run records its author ids; the slice takes never-swept authors, then the least recently swept |
| Keep | `author-sweep:<code>` and `stats:<code>` list-fetch the same windowed works | kept: the sweep's unique yield is works OpenAlex does not attribute to the institution |
| Changed | Nightly `harvest_stats` re-listed the home corpus every night | removed 2026-12-14: weekly `stats:<code>` covers citation freshness |
| Changed | `stats:<code>` ran after `author-sweep:<code>`, which spends the daily OpenAlex credits down to the reserve, so the stats listing was skipped (seen live 2026-12-14: `stats:ut` reserve stop) | changed 2026-12-14: stats runs first, the sweep takes what is left |

## Concurrency rules

Dependencies. `needs` marks a hard dependency: when a stage fails, every stage that needs it is skipped. `after` is ordering only: the stage starts once the earlier stage has finished, even when that stage failed. Both lists must name stages earlier in the list, which `check_order` in `wave_dag.py` verifies, so the list is a valid topological order and `--from` never strands a dependency.

Scheduling. `JB_WAVE_CONCURRENCY` (default 3) caps how many stages run at once. Resource groups cap specific stages further: `openalex` allows 2 concurrent priced OpenAlex stages, `heavy` allows 1 CPU-heavy build at a time, and `pure-oai:<code>`, `crossref` and `openaire` allow 1 each. A group not listed in `GROUP_LIMITS` defaults to 1, which is what keeps one heavy client per institution OAI endpoint. Pending stages launch in critical-path order, longest remaining chain first.

Journals writes. Every writer of the `journals` table takes `journals_write_lock` (`pg_advisory_xact_lock(7340001)`, defined in `harvest/follow.py`) before it writes. Writers queue for the short write while their reads, network calls and model inference overlap. The lock was added after concurrent journals writers deadlocked on 2026-12-01; with it in place, no stage needs a position-only barrier around the journals tail.

Funder links. Three stages rebuild `funder_links` by delete plus insert: `harvest_openalex_funders`, `harvest_openaire_funders` and `funder-ror-map`. They serialize on `FUNDER_LINKS_LOCK_KEY` (`pg_advisory_xact_lock(7340002)`, defined in `harvest/funders.py`), so one rebuild's delete and inserts land atomically and no rebuild deletes another's rows mid-flight.

Critical path. The source wave's critical path is about 10.5 hours against about 19 hours for strict serial execution (one institution); the refresh wave's is about 45 minutes against about 2.5 hours serial. Check a plan without a database:

```
cd backend && JB_SKIP_EMBEDDING_WARMUP=1 uv run python jobs/wave_dag.py refresh_wave --plan
```

`source_wave --plan` needs the database because it reads the active institutions, so skip it; the refresh plan shows the same needs, after, groups and critical-path columns.
