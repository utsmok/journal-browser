# Portico

What the source is, how we read it, and why there is no client. Part of
the `websources` package (docs/plans/web-sources-apis.md, section 6.5).

## Source facts

- Portico (portico.org) is the ITHAKA/JSTOR preservation archive. It has
  no REST API, but it publishes its e-journal holdings as a direct
  download: `https://api.portico.org/holdings/e-journals.xlsx`
  (about 7.8 MB, HTTP 200, no login, regenerated continuously; the
  Introduction sheet states the "as of" date).
- The `Details` sheet holds one row per title content set: Publisher,
  Title, Society, Print ISSN, e-ISSN, PCA, Status, Years, ContentSet Id,
  Holdings. Two banner rows sit above the header. ISSN cells use the
  placeholder `N/A`. ~45,400 rows (December 2026), of which ~43,900 have
  status `preserved` and ~1,500 `queued` (committed, nothing processed
  yet). A title can appear in several rows (one per content set), and the
  same Print ISSN can appear under more than one publisher.

## What the module does

`parse.py` is parsing and format checks only, with no client, no models,
and no I/O:

- `parse_holdings` reads the Details sheet with openpyxl (read-only mode,
  dimensions reset — the sheet's dimension record undercounts its row
  count), locates the header by content under the banner rows, and
  returns typed `PorticoRow` items. It fails with `SourceChangedError`
  when the sheet is gone or the header lost one of the read columns.
- `_extract_issns` extracts all ISSN-shaped tokens in cell order using
  bibliofabric normalization (handling comma-separated multi-ISSN cells);
  empty and `N/A` cells yield empty tuples and `None` scalar fields.
- `year_span` reduces a Years cell ("2014-2026", "-" for queued titles)
  to the (first, last) year it mentions.

The storage side (ISSN-L resolution through the harvested issn_map,
merging content-set rows, the journal_archives table) stays in
`journal_browser.harvest.preservation`.

## What breaks, and what the module does about it

- Portico renames or drops a column, or moves the Details sheet:
  `SourceChangedError`, the run fails.
- A queued title has no Years value: `year_span` returns None and the
  archive row stores the status without years.
