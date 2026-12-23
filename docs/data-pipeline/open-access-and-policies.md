# Open access status, fees, and policies

This guide explains how the browser decides how open a journal is, what it charges, where authors may deposit their manuscripts, and what the browser knows about its preservation, AI policy, and integrity. The browser combines what DOAJ and OpenAlex declare, the fees that OpenAPC reports as paid, the open access status of the journal's recent works, Scimago metrics, and the self-archiving rules in Jisc Open Policy Finder.

## Open access type of a journal

Each journal gets one open access type. The browser tries six rules in order, and the first rule that fits decides:

1. Gold. The journal is open access (DOAJ lists it, or OpenAlex marks it open access), and there is evidence of a fee: the combined DOAJ and OpenAlex record declares an APC, OpenAPC records paid fees, or OpenAlex lists an APC price while DOAJ doesn't call the journal free. A payment in OpenAPC outweighs a DOAJ statement that the journal is free. An OpenAlex list price doesn't.
2. Diamond. The combined record says diamond, because DOAJ declares that the journal charges nothing. A journal is also diamond when it is open access and OpenAIRE marks at least one of its works as published in a diamond journal. The OpenAIRE mark alone isn't enough: OpenAIRE files a work under the journal of its own record, so a work that also appeared in another journal carries that journal's mark.
3. Observed status. If the rules above don't decide, the browser takes the most common open access status among the journal's stored works, leaving out green. A journal gets that status when it is `gold`, `diamond`, or `hybrid`. If the most common status is `bronze`, `closed`, or `green`, the next rule applies.
4. Hybrid. An active publishing deal of the institution covers the journal.
5. Open access status unknown. OpenAlex marks the journal open access, but there is no confirmed fee and no statement that it is free.
6. Subscription. Every other journal.

The split between gold and diamond comes from combining the stored DOAJ and OpenAlex records of a journal into one answer about its fees and model. DOAJ decides about fees. A journal that DOAJ declares free is therefore diamond, even when OpenAlex lists a price. The journal page shows the values from both sources beside the combined answer. Four rules apply on top: the status observed in works, the deal rule for hybrid, the OpenAIRE diamond mark, and the OpenAPC payments that outweigh DOAJ. On a new installation before combined venue facts are computed, DOAJ fields apply directly.

## Open access status of a work

Single publications, institutional trends, and cited works use six statuses:

- Diamond means the work is in a fully open access journal that charges authors nothing.
- Gold means the work is in a fully open access journal, which usually charges an article processing charge (APC).
- Hybrid means the work is open access under an open licence in a subscription journal, often paid through a deal.
- Green means the publisher's version is behind a paywall, and a free copy is in an open repository.
- Bronze means the work is free to read on the publisher's website without an open licence, so the publisher can close it later.
- Closed means the work is only available through a subscription or a purchase.

## Article processing charges

The browser shows one fee per journal and keeps list prices, declared maximums, and paid amounts apart. It takes the first of these that exists:

1. The list price in OpenAlex. The browser prefers euros, then US dollars, then the first currency listed. Other currencies are converted to euros at the European Central Bank (ECB) rate of January 1 of the current year. A currency without an ECB rate stays in its own currency and doesn't take part in euro filters.
2. The maximum fee declared in DOAJ, converted to euros the same way. DOAJ records the highest fee a journal charges, which can be higher than the usual fee; the journal page shows it separately, marked as a declared price.
3. The payments reported to OpenAPC. The browser shows the lowest and highest euro amount in the two most recent reporting periods. Sorting prefers list prices (from OpenAlex or DOAJ) first and otherwise uses the OpenAPC euro mean in the latest reporting period. Rows with zero euros, which agreements paid centrally, and rows without an amount are counted separately and left out of averages and ranges.

## Scimago metrics

Scimago Journal Rank supplies the SJR score, the subject quartiles (`Q1` to `Q4`), and the h-index of each matched journal. The journal page shows these numbers, together with OpenAlex two-year mean citedness, as context under DORA's principle that research is judged on its own merits rather than on the journal it appears in; they never filter, sort, or rank search results.

When a Scimago export shows a hyphen instead of a quartile, the browser treats the quartile as missing and shows the most recent valid quartile, or none. Scimago counts citations over several years, so its values usually run one to two years behind. The numbers are used here under CC BY-NC 4.0, so you can reuse them for non-commercial purposes only, with SCImago named as the source.

## Green open access and Jisc Open Policy Finder

Jisc Open Policy Finder collects publishers' self-archiving rules. The browser matches them to journals by ISSN only. Each journal record covers up to three versions of a manuscript:

- `submitted`, the version before peer review.
- `accepted`, the author's accepted manuscript.
- `published`, the publisher's final version.

For each version, Jisc lists where authors may deposit it, which licence it needs, the embargo in months, and whether an extra open access fee applies. When every route for a version that states a fee requires payment, the browser marks the version as paid only and doesn't count it as free green open access.

The green rating of a journal names the most open version that authors may deposit without a fee, checking `submitted`, then `accepted`, then `published`. When the publisher forbids self-archiving outright, the journal has no green route, even if Jisc lists single routes.

## Funder policy compliance

When you filter by a funder, the browser checks each journal against five rules in order:

1. If the publisher forbids self-archiving, the journal doesn't comply.
2. Gold and diamond journals comply.
3. A journal that an active deal covers complies, when the funder's policy is available as structured rules.
4. A journal with a free green route complies if the embargo and the deposit deadline fit the policy. If the funder requires deposit as soon as possible, the browser adds a warning.
5. Every other journal doesn't comply.

When a funder's policy is only available as text, the browser shows no compliance result, and you need to check the policy yourself.

## Journal levels from national registers

Two national registers rate journals, and the journal page shows their levels next to the Scimago metrics. The Finnish Publication Forum (JUFO) rates a journal from 0 to 3, where 3 is highest. The Norwegian register of scientific channels, published by HK-dir, uses level 1 for scientific journals, level 2 for the most highly rated ones, and level 0 for journals it doesn't consider scientific. A publisher marked X is being evaluated.

A journal can have both levels, one, or none, because each register lists its own country's selection. Each level links to its entry in the register. Every week the browser downloads both registers, matches their ISSNs to journals, and replaces all stored levels, so a journal that left a register loses its level. The JUFO year is the most recent year in its level history. The Norwegian year is the most recent year with a level.

## Digital preservation

The **Preservation** section of a journal page lists the archives that hold the journal's content. The list combines three free sources and is rebuilt every week:

- Portico's list of preserved e-journals, with Portico's status ("preserved", or "committed" for content Portico hasn't processed yet) and the years it holds.
- The preservation services named on the journal's DOAJ record, which include national libraries.
- The archives that publishers name when they register works with Crossref, combined per journal, with the years of the works that name them.

When none of the three sources lists the journal, the page says so and links the study by Laakso and others (2021), "Open is not forever", which found open access journals that disappeared from the web together with their content. A journal that no source lists isn't necessarily at risk, because the sources cover journals unevenly.

The Keepers Registry (keepers.issn.org) records who preserves each serial worldwide, but it has no open API. Its data only appears inside the record pages of the ISSN Portal, so the browser can't read it.

## AI training and text-mining policy

Every week the browser checks the website that hosts a journal and records what it says about AI training and text and data mining (TDM). A publisher's host is the most common domain among the homepages of its journals. A journal with a domain of its own is checked on that domain. A host that answered less than 28 days ago is skipped. When a host doesn't answer, the browser keeps its earlier result and tries again the next week. The requests identify themselves as Open Journal Browser and fetch these files:

- `robots.txt`. The browser reads the rules for GPTBot, CCBot, Google-Extended, and ClaudeBot, and the general `*` rules. For each crawler it decides whether the crawler may fetch the home page, following the Robots Exclusion Protocol: rules for the crawler by name beat the general rules, the longest matching path wins, and `allow` wins a tie.
- The same `robots.txt`, read for `Content-Usage` lines, such as `train-ai=n`, from the IETF drafts on AI preferences, and for `License:` lines, which link to a licence file under the RSL standard.
- `/.well-known/tdmrep.json`, the reservation file of the W3C TDMRep standard. If the file is missing, the browser reads the `tdm-reservation` and `tdm-policy` headers of the home page, then the HTML meta tags with those names. "Rights reserved" means the publisher reserves its text and data mining rights, which is the opt-out in article 4 of EU Directive 2019/790. A policy link can explain how to get a licence.
- `/ai.txt`, a free-text statement in the format that Spawning proposed. When the file exists, the page shows its first lines.

The journal page shows the result next to the licence information, as short statements that link each source file, such as "robots.txt blocks GPTBot, CCBot" or "rights reserved (TDMRep), policy". The publisher page shows the same statements for the publisher's website. A host where none of the files answered shows nothing. Because of the 28-day interval, a result is usually up to four weeks old, and older when the website stopped answering. The table of data sources on the about page shows when the check last ran.

## Integrity signals

The **Integrity signals** section of a journal page collects evidence about how the journal publishes. It shows each signal on its own, with its source, and doesn't combine them into a score. A journal with retractions isn't a bad journal for that reason alone. The signals are facts to weigh, not a verdict.

The browser computes the signals for every journal after each nightly refresh, and the page reads the stored results. The section covers these signals:

- Retractions. The number of retracted works per 10,000 tracked works in the journal, with a table of works and retractions per year. Both numbers count the same tracked works stored across the hosted institutions in this browser. The main count includes a retraction when OpenAlex marks the DOI as retracted and Crossref confirms it. Works that only OpenAlex marks are shown separately, because OpenAlex also marks some corrections as retractions. A journal with few tracked works in the period shows no rate.
- Transparency declarations. The journal's answers to DOAJ's questions on the principles of transparency, such as its waiver policy, its editorial board page, plagiarism screening, and its deposit policy, with a link to the DOAJ record.
- Delisting. A match with DOAJ's list of withdrawn journals, shown as "removed from DOAJ on ⟨date⟩: ⟨reason⟩".
- Hijacked-journal checker. A match by ISSN or title with the Retraction Watch Hijacked Journal Checker, which lists journals that fake websites imitate. The section links the checker when the journal is on it.
- Hyperprolific authors. The share of authors on tracked works in the journal across the hosted institutions whose OpenAlex profile shows more than 25 works in one year, counted over all journals. A high share doesn't accuse anyone, but a journal where much of the output comes from a few very productive authors deserves a closer look.
- Metadata completeness. The share of the journal's Crossref records that include ORCIDs, affiliations, references, and abstracts, for recent and older works. The **Crossref deposits** card shows the same figures.

The browser doesn't read two related sources. The list of journals that Web of Science dropped needs a login. The full Retraction Watch database isn't loaded yet, so retractions come from the Crossref checks described above.

## Limits

- Jisc reviews publisher policies from time to time, so a self-archiving rule can change between two refreshes of the browser.
- The browser shows Jisc's conditions and licences word for word, as the Creative Commons Attribution-NonCommercial-NoDerivatives licence (`CC BY-NC-ND`) of the data requires.
- Jisc records an embargo in months only when the policy states it in a structured field. An empty embargo doesn't mean there is none, because some policies mention the embargo only in their notes.
- A manuscript version can have several deposit routes, some free and some paid. The browser marks the version as paid only when every route that states a fee requires payment.
- A journal whose type comes only from the status of its stored works reflects the time those works were collected. A later change of model by the journal can be missing.
