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

## Caveats and limits

- **Policy currency**: Jisc reviews and updates publisher policies periodically, so self-archiving rules can change between browser refreshes.
- **Verbatim license terms**: Jisc route conditions and licenses appear verbatim under Creative Commons Attribution-NonCommercial-NoDerivatives (`CC BY-NC-ND`) terms and are never paraphrased.
- **Empty embargo fields**: Jisc records embargo length in months only when stated in structured fields. An empty embargo field never guarantees zero embargo, because some policies state embargo periods only in free-text notes.
- **Mixed fee routes**: A manuscript version can list several deposit paths, some free and some paid. A route becomes fee-only only when every fee-stated entry requires payment.
- **Observed status snapshots**: Journals classified only through the stored OpenAlex works reflect conditions when those works were harvested and may not reflect later journal model changes.
