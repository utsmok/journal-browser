# OA Forward

What the site is, how we read it, and what we would ask an API for. Part
of the `websources` package (docs/plans/web-sources-apis.md, section 6.2).

## Site facts

- OA Forward (formerly the ESAC registry) publishes one Google Sheet with
  a row per agreement reported to it, national and local, plus one
  WordPress page per agreement with the reported terms. The sheet address
  is a hardcoded `/pub?output=csv` export link; agreement pages are
  WordPress children of page 724.
- The site exposes the WordPress REST API. `GET
  /wp-json/wp/v2/pages?slug=<slug>` answers the page object (1,757
  agreement pages on 2026-12-09), whose `content.rendered` carries the
  same table the public page renders. `parse_agreement_page` parses
  either payload; on the ACM page both give the same 11 conditions and
  article types.
- The public page parser depends on `table tr` rows and exact label
  strings, so a theme change removes the terms without any error. The
  REST route reading the same markup does not fix that, only the fetch.

## Request volume and crawl order

One weekly run fetches the registry CSV, then one page per matched
agreement (19 on 2026-12-09: the agreements a hosted institution signed
itself), strictly sequentially. Each page is one REST request by slug;
when the REST route answers with an error, an empty list or a body
without `content.rendered`, the client fetches the HTML page instead.
Both payloads are saved to the landing store before they are parsed, the
REST JSON under entity type `agreement-json` and the HTML page under
`agreement`, so parity runs can tell the two routes apart. The landing
store held 57 stored agreement pages (19 pages and their earlier
versions) when the module moved; the replay parity over all of them is
the acceptance check for any parser change (web-sources plan 4.2 kind 4).

## What breaks, and what the module does about it

- A registry sheet that lost a required column raises
  `SourceChangedError` and fails the run.
- An agreement page whose table is gone parses to `conditions_text:
  None` without an error, so terms disappear while the page still parses.
  The nightly guard against this is the harvest's drop guard (web-sources
  plan 4.3), not the parser.
- A REST route that is switched off or broken costs one failed request
  per page and then the HTML fallback. A blocked route (a challenge
  page) raises `AccessBlockedError` instead of hammering the HTML pages.

## What we would ask an API for

1. Document the REST route as a supported channel.
2. Publish the terms as structured fields instead of an HTML table.
3. A dated export of the index, whose sheet address is hardcoded today.

In the OA Forward focus session of February 2026 the working group called
deals that are open and machine-readable by default too big a job for
now, and announced that the Excel download of the registry now includes
all fields.
