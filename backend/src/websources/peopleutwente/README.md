# people.utwente.nl

What the site is, how we read it, and what we would ask an API for. Part
of the `websources` package (docs/plans/web-sources-apis.md, section
6.3).

## Site facts

- people.utwente.nl is the university's public employee directory. It
  has an official People Pages API with an OpenAPI document, but it
  needs a key, so under plan decision 3 the scrape is the permanent
  implementation.
- The directory search UI calls an internal JSON-RPC route
  (`wh_services/utwente_ppp/rpc/`, method `SearchPersons`) that answers
  `application/json` with `{id, error, result: {options, resultshtml,
  totalcount}}`. `resultshtml` is a server-rendered fragment of up to
  ten `div.ut-person-tile` tiles (title `h3.ut-person-tile__title`,
  link slug in `data-link`, portrait in `img.ut-person-tile__image`,
  org abbreviation lines in `.ut-person-tile__orgs`). There is no cookie
  wall. A query no person answers returns `totalcount 0` and an empty
  `resultshtml`, which is a miss, not a break.
- A profile page (`people.utwente.nl/<slug>`) carries the canonical
  name in `h1.pageheader__title` (title and common-name suffix as
  separate spans), a `mailto:` link, the org linklist
  (`.widget-linklist--smallicons`, org rows link to utwente.nl unit
  pages and the faculty row is tagged with one of BMS/ET/EEMCS/ITC/TNW),
  and the decisive signal: a link to the public Pure portal
  (`research.utwente.nl/en/persons/<pure uuid>`).
- Portraits are served as AVIF only, no content negotiation; the URL
  appears only on the tile. The module validates `*.utwente.nl` over
  https, caps at 1 MB, and sniffs PNG/JPEG/AVIF magic bytes.

## Request volume and crawl order

One run walks the author roster: one SearchPersons call per author, up
to five profile fetches for same-named candidates, and one portrait
download per served outcome. `CONCURRENCY` (20) pipelines stay in
flight, the rate the same endpoint has proven to take. Pages are parsed
in memory; the harvest stores the profile dict verbatim in
`source_records` and portrait bytes in `people_utwente_persons`. The
harvest stays unscheduled until the privacy review ends.

## What breaks, and what the module does about it

- Transport failures and plain non-200 answers are soft (`[]`/`None`):
  the author lands as a 'missed' row and `--retry-missed` re-attempts
  it. One flaky request must not fail an author.
- A 429, 5xx or transport error is retried twice. A 429 that persists
  raises `RateLimitedError`: the author gets no row and the next run asks
  again.
- A 403 or a challenge body raises `AccessBlockedError`; a non-JSON or
  reshaped RPC answer and a profile page without its `h1` raise
  `SourceChangedError`. Drift must not look like a directory miss.
- The harvest adds the match keys (`name_clean`, `common_name`) with
  `journal_browser.harvest.name_keys`; matching is journal-browser
  logic, so this package imports nothing from it.
- The harvest's drop guard compares the `matched` count with the last
  full run (web-sources plan 4.3); the job has to name the key when it
  is scheduled.

## What we would ask an API for

The People Pages API covers the data but needs a key. The full request:

1. Key-free read access for institutional research-integrity use, or a
   signed machine account.
2. A search endpoint that returns structured person records (name,
   orgs, portal uuid, portrait URL) instead of HTML tiles.
3. A `modified` date per person, so unchanged profiles can be skipped.
4. Stable slugs and a documented licence for portrait reuse.
