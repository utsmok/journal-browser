# Scimago

What the source is, how we read it, and why there is no client. Part of
the `websources` package (docs/plans/web-sources-apis.md, section 6.5).

## Source facts

- scimagojr.com publishes one CSV export per year
  (`journalrank.php?year=<y>&out=xls`; the file is semicolon-separated
  text despite the `xls` parameter) and answers scripts with a bot
  challenge, so the export is a manual download done in a browser. The
  step-by-step procedure lives in DEPLOYMENT.md under "Manual and repair
  jobs".
- Three exports are tracked in git as first-boot seeds
  (`backend/data/scimagojr/export_2022..2024.csv.gz`); the loader reads
  the landed copies `backend/landing/scimagojr/export_<year>.csv` and
  never the network.

## What the module does

`parse.py` is parsing and format checks only, with no client, no models, and no
I/O:

- `parse_export` decodes latin-1, skips preamble lines, and fails with
  `SourceChangedError` when the header lost a required column or lacks
  the `Total Docs. (<year>)` column for the year in the file name, so a
  wrongly named file is rejected instead of mislabelling a year of
  metrics.
- `issn_candidates` splits the ISSN cell (the export lists bare 8-digit
  ISSNs, several per cell) and drops checksum failures.
- `metric_values` maps one row onto the `scimagojr_metrics` columns;
  decimal commas, `-` quartiles and non-column extras pass through.

The storage side (the ISSN index, journal matching, upserts) stays in
`journal_browser.harvest.scimagojr`.

## What breaks, and what the module does about it

- Scimago renames or drops a column: `SourceChangedError`, the run fails.
- A file named for the wrong year: rejected by the year-column check.
- A year that silently loads far fewer rows than last time (a truncated
  download): the harvest's drop guard (web-sources plan 4.3), with one
  `rows_<year>` key per loaded export; rerun with `--allow-drop` to
  accept.
