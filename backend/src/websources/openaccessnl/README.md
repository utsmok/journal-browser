# openaccess.nl

What the site is, how we read it, and what we would ask an API for. Part
of the `websources` package (docs/plans/web-sources-apis.md, section 6.1).

## Site facts

- openaccess.nl is the national open-access site run by UKB. The deal
  pages are Drupal 11 content; the core JSON:API module is disabled
  (`/jsonapi` answers 404, `?_format=json` answers 406, and the pages
  make zero data XHR requests). Every useful fact is in the
  server-rendered HTML.
- The overview page (`/en/publishing/publisher-deals`) has two tab panes
  (`#current`, `#archive`); each deal is a `tr.row-header` row with the
  publisher link in `td.views-field-title` and the duration in
  `td.views-field-field-looptijd-deal`.
- A publisher page (`/en/publisher/<slug>`) lists its historical deals as
  `.licence-data-item` blocks: a definition table (duration, per-year OA
  article counts, status licence) plus a read-more link to the deal page.
- A deal page (`/en/publisherdeal/<slug>`) is body text structured by
  `<p><em><strong>Title</strong></em></p>` section markers ("License and
  conditions", "How does it work?"). Caps are stated in prose
  ("In 2024, ... a maximum of 733 articles. In 2025, ... 707 ..."), which
  `parse_deal_page` pairs into `cap_numbers` and flags as ambiguous when
  the pairing is not clean.
- Fixed commits touched the parsers on 2026-11-20 and 2026-12-01; the
  layout has been stable otherwise.

## Request volume and crawl order

One weekly run fetches about 100 documents, strictly sequentially: the
overview, then 26 publisher pages, then 70 deal pages. Every document is
saved to the landing store before it is parsed, so a break leaves the
page the parser choked on in `landing/openaccess.nl/`. The landing store
held 406 stored publisher/deal versions when the module moved; the
replay parity over all of them is the acceptance check for any parser
change (web-sources plan 4.2 kind 4).

## What breaks, and what the module does about it

- An overview or publisher page that parses to nothing raises
  `SourceChangedError` and fails the run: silent empty output would look
  like "no deals today".
- A deal page never raises. Facts the page may legitimately omit come
  back as `None` plus `curation_reasons` entries, which the harvest
  stores as curation flags.
- A deal page failing to fetch or parse is isolated and recorded as a
  parse failure; the other deals continue. A bot wall
  (`AccessBlockedError`) fails the run immediately.
- The harvest's drop guard compares `publishers` and `deals_parsed` with
  the last full run and fails the run on a drop of more than 30 percent
  unless it is started with `--allow-drop`. That is the check that
  catches a page that still parses but states fewer deals.

## What we would ask an API for

The cheapest request is configuration, not development: Drupal can
enable JSON:API for the deal content types, or add a REST export to the
deals view. The full request:

1. The `Deal` fields the module extracts (summary, conditions, workflow,
   article types, cap numbers and text, contract PDF URL).
2. A `modified` date per deal, so unchanged pages can be skipped.
3. Stable slugs.
4. A licence for reusing the deal texts (the site states none).
5. A contact for errors.

The OpenAccess.nl strategy for 2026 (published by UKB) does not mention
an API or machine-readable data.
