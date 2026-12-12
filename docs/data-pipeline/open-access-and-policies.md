# Open access status, fees, and policies

Open Journal Browser combines directory declarations, observed payments, recent publication samples, citation metrics, and publisher self-archiving rules to describe how open a journal is and what publishing or archiving options apply.

## Journal open access types

Each journal receives one open access type calculated from six rules evaluated in order, where the first matching rule wins:

1. **Gold**: The journal has open access evidence (listed in DOAJ or marked open access in OpenAlex) and any fee evidence (the fused venue model declares an APC, OpenAPC records paid fees, or OpenAlex lists APC prices when DOAJ has not declared the journal free). Observed OpenAPC payments override a DOAJ no-APC claim; an OpenAlex list price does not.
2. **Diamond**: The fused venue model returns diamond (DOAJ declares the journal free of charges), or the journal has open access evidence and OpenAIRE marks at least one of its publications as published in a diamond journal. The OpenAIRE flag alone is not enough, because OpenAIRE files a publication under the journal of its own record, and a publication that also appeared in another journal inherits that journal's flag.
3. **Observed status**: When neither the fused model nor fee data resolves the model, the browser takes the modal non-green open access status over all stored works linked to the journal (the OpenAlex sweep's per-journal work set), applying `gold`, `diamond`, or `hybrid` when the mode is one of those. Observations of `bronze`, `closed`, or `green` fall through.
4. **Hybrid**: The journal is covered by an active open access publishing deal for the institution.
5. **OA status unknown**: The journal carries open access evidence in OpenAlex with no confirmed charge or fee-free model.
6. **Subscription**: All remaining journals.

The gold-versus-diamond split comes from bibliocanon's venue fusion: the app feeds the stored DOAJ record and the stored OpenAlex source payload through the library offline and stores the fused charge answer (`has_apc`) and model (`diamond`/`gold`/`open`) on the journal row. DOAJ is the charge canon, so an OpenAlex list price no longer overrides a DOAJ declaration that the journal is free; such a journal reads diamond, and the journal detail page lists both sources' values under the fused field provenance. What stays local: the works-observed color, the deal-based hybrid rule, the OpenAIRE diamond flag, and the OpenAPC paid-evidence override, none of which bibliocanon models. Until the fusion job stamps a journal (a fresh install before the first run), the raw DOAJ columns decide with the previous rules.

## Work-level open access statuses

Individual publications, institutional trends, and cited works use six standard open access categories:

- **Diamond**: Published in a fully open access journal that charges no author fees.
- **Gold**: Published in a fully open access journal, usually with an article processing charge.
- **Hybrid**: Published open access under an open license inside a subscription journal, often through an institutional deal.
- **Green**: Published behind a paywall on the publisher site with a free copy deposited in an open repository.
- **Bronze**: Free to read on the publisher website without an explicit open license, meaning the publisher can put the work behind a paywall later.
- **Closed**: Available only through subscription, purchase, or paywall.

## Article processing charges

Publication fee displays follow a three-level priority order so list prices are kept separate from observed payments and maximum declarations:

1. **OpenAlex list prices**: Displayed first when present, preferring EUR, then USD, then the first listed currency. Non-euro amounts convert to euros at the European Central Bank exchange rate on January 1 of the current year. Currencies without an ECB reference rate stay in their original currency and stay out of euro filters.
2. **OpenAPC observed payments**: Shown when OpenAlex has no list price, reporting the observed minimum and maximum euro range across the two newest reporting periods. Sorting uses the newest period's highest single reported payment so multi-article averages do not hide list prices. Centrally paid zero-euro agreement rows and missing amounts are counted separately and left out of averages and ranges.
3. **DOAJ declared maximums**: DOAJ publishes the highest fee a journal charges, which can exceed a typical fee. These declarations drive the gold versus diamond split and appear separately on journal detail pages with a declared-price notice.

## Scimago metrics

Scimago Journal Rank supplies SJR scores, subject quartiles (`Q1` to `Q4`), and journal h-index values for matched journals.

When a Scimago export lists a hyphen instead of a quartile, the browser treats it as missing and displays the newest valid quartile or none. Because Scimago relies on multi-year citation windows, its indicators typically trail current publishing by one to two years.

## Green open access and Jisc Open Policy Finder

Jisc Open Policy Finder curates publisher self-archiving policies matched strictly by validated 8-character ISSN. Each journal record covers up to three manuscript versions, which are `submitted` (before peer review), `accepted` (author accepted manuscript), and `published` (final publisher version).

For each version route, Jisc lists permitted deposit locations, repositories, license requirements, embargo months, and whether an additional open access fee applies. A route where every fee-stated entry requires payment is marked fee-only and excluded from free green open access.

The summary green open access rating picks the freest permitted version without an open access fee, preferring `submitted`, then `accepted`, then `published`. When a publisher prohibits open access self-archiving outright, the journal receives no green route even if individual route records exist.

## Funder policy compliance

When you filter by a funder, the browser evaluates compliance using five ordered rules:

1. If the publisher prohibits open access self-archiving, the journal does not comply.
2. Gold and diamond open access journals comply.
3. Journals covered by an active institutional publishing deal comply when the funder uses structured policy rules.
4. Journals with a free green open access route comply subject to embargo length and deposit-timing checks, showing an extra warning if the funder requires deposit at the earliest opportunity.
5. All other journals do not comply.

Funders whose policies are available only as free text receive no automated compliance badge and prompt manual checking.

## Journal levels from national registers

Two national research-quality registers rate journals next to their quartile on the journal page. The Finnish Publication Forum (JUFO) grades a channel from 0 to 3, with 3 the highest. The Norwegian register of scientific channels, published by HK-dir, uses level 1 for standard scientific channels, level 2 for the highest-ranked ones, and 0 for channels classified as not scientific; entries marked X are publishers currently under evaluation.

A journal can carry both ratings, one, or none, because each register covers a different country's list. Each rating links to its entry in the source register. The nightly `channel-levels` job downloads the JUFO level dump and the Norwegian bulk CSV, resolves their ISSNs through the journal ISSN map, and replaces every stored rating, so journals that left a register lose their rating. The JUFO level year is the newest year in the level history; the Norwegian level year is the newest year with a value.

## Digital preservation

Each journal page shows a Preservation section listing the archives that hold the journal's content, joined from three free sources and rebuilt weekly:

- **Portico**: the e-journal holdings file (a direct download from api.portico.org), with Portico's own status ("preserved", or "committed" for titles queued before any content is processed) and the year span of the Years column.
- **DOAJ**: the preservation services named on the journal's DOAJ record, which include national libraries.
- **Crossref**: the archives publishers declare on their work deposits, aggregated per journal with the year span of the works that name them.

When none of the three sources lists the journal, the page says so and links the reason it matters: Laakso et al. (2021), "Open is not forever", documented hundreds of open access journals that disappeared together with their content. Absence of a listing is not proof that a journal is unsafe, because coverage is uneven.

The Keepers Registry (keepers.issn.org) tracks who preserves each serial worldwide, but it has no open API; its data appears only inside ISSN Portal record pages, so the browser cannot read it automatically. This is a known gap.

## AI training and text-mining policy

Each week the browser probes the platform that hosts a journal and records what it discloses about AI training and text and data mining. The platform host is derived from the journals' homepages: the most common registrable domain across a publisher's journals becomes the publisher's platform host, and a journal on its own domain is probed there. Four files are fetched per host, with short timeouts and a polite User-Agent naming Open Journal Browser:

- `robots.txt`, read for the agent groups of GPTBot, CCBot, Google-Extended, and ClaudeBot, plus the fallback `*` group. A verdict says whether each crawler may fetch the site root, following the precedence rules of the Robots Exclusion Protocol (a crawler's own group wins over `*`; the longest matching path wins; `allow` breaks ties).
- The same `robots.txt` is also read for `Content-Usage` lines (the IETF aipref drafts, e.g. `train-ai=n`) and `License:` lines (the RSL standard's link to a licence file).
- `/.well-known/tdmrep.json`, the W3C TDMRep reservation file. When it is missing, the TDMRep `tdm-reservation` and `tdm-policy` HTTP headers on the homepage answer instead, then the HTML meta tags of the same names. "Rights reserved" means the publisher reserves text-and-data-mining rights (the opt-out of EU Directive 2019/790 article 4); a policy link may say how to license it.
- `/ai.txt`, Spawning's free-form statement. No large publisher ships one today; a present file is shown with its first lines as a summary.

The journal page shows the result next to the license information as short facts with each source file linked, for example "robots.txt blocks GPTBot, CCBot" or "rights reserved (TDMRep), policy". The publisher page shows the same facts for the publisher's platform. A host where nothing answers shows no block. Answers are re-probed at most once every seven days; the freshness table on the about page tracks the probe run as "AI and TDM policies".

## Integrity signals

Each journal page has an Integrity signals section that collects evidence about the journal's publishing practice. The section shows each signal separately with its source and never combines them into a score. A journal with a retraction history is not thereby a bad journal; the section describes itself as signals, not a verdict.

The signals are precomputed per journal by `jobs/build_journal_integrity.py` into the `journal_integrity` table after each refresh wave; the API reads only that table. The section covers:

- **Retractions**: the share of the journal's stored works that a retraction source flags, per 10,000 works, plus a per-year table of works and flagged works. The numerator and denominator cover the same works: the flags come from the stored `work_retractions` table (built by `harvest_work_retractions.py`, which checks each DOI flagged by OpenAlex against Crossref) and the work counts from the stored OpenAlex works of the journal. Crossref-confirmed counts lead; works flagged only by OpenAlex are shown separately, because OpenAlex also marks some corrections as retracted. The rate is computed only when the store holds enough of the journal's works to make it meaningful, and the hint states the coverage.
- **Transparency declarations**: the journal's answers to DOAJ's Principles of Transparency questions (waiver policy, editorial board page, plagiarism screening, deposit policy), stored in `journals.doaj_principles` by the DOAJ harvest and shown with a link to the journal's DOAJ record.
- **Delisting**: a match against DOAJ's change log of withdrawn journals (`websources/doaj_changelog`, two Google Sheets exported as workbooks), shown as "removed from DOAJ on ⟨date⟩: ⟨reason⟩" with the withdrawal date and reason.
- **Hijacked-journal checker**: a match by ISSN or title against the Retraction Watch Hijacked Journal Checker sheet (`websources/hijacked`), which lists journals impersonated by cloned sites. The section links the checker when the journal matches.
- **Hyperprolific authors**: the share of the journal's recent stored authors whose OpenAlex author profile reports more than 25 works in one year, counted across all venues, not only this journal. A high share does not accuse anyone; authorship patterns that concentrate output in one place are a known integrity risk factor.
- **Metadata completeness**: the journal's Crossref coverage figures (ORCIDs, affiliations, references, abstracts, current versus backfile), which the Crossref deposits card also shows.

Two related sources are not read. The Web of Science Master Journal List delisting feed requires a login, so the browser cannot watch it. The Retraction Watch retraction database itself (the full CSV behind the Hijacked Journal Checker's parent project) is distributed through a loader that ships separately in the bibliofabric package; until that release lands, the browser computes retraction signals from the stored Crossref checks described above.

## Caveats and limits

- **Policy currency**: Jisc reviews and updates publisher policies periodically, so self-archiving rules can change between browser refreshes.
- **Verbatim license terms**: Jisc route conditions and licenses appear verbatim under Creative Commons Attribution-NonCommercial-NoDerivatives (`CC BY-NC-ND`) terms and are never paraphrased.
- **Empty embargo fields**: Jisc records embargo length in months only when stated in structured fields. An empty embargo field never guarantees zero embargo, because some policies state embargo periods only in free-text notes.
- **Mixed fee routes**: A manuscript version can list several deposit paths, some free and some paid. A route becomes fee-only only when every fee-stated entry requires payment.
- **Observed status snapshots**: Journals classified only through the stored OpenAlex works reflect conditions when those works were harvested and may not reflect later journal model changes.
