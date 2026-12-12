# websources/hijacked: Retraction Watch Hijacked Journal Checker

The checker's data is one public Google Sheet (linked from
retractionwatch.com/the-retraction-watch-hijacked-journal-checker and
abalkina.com; 490-ish entries as of 2026-12). The CSV export of its data
tab is fetched weekly by `jobs/load_hijacked_journals.py`, parsed by
`parse.parse_hijacked_sheet`, and loaded full-replace into
`hijacked_journal_entries` (models/journal_integrity.py).

Sheet layout: row 1 is a preamble (created/updated dates, donation
note), row 2 carries the header (`Hijacked Journal Title`, `URL
(Hijacked)`, `ISSN (Hijacked)`, `Original journal`, `ISSN (Original)`,
`URL (Original Journal)`). The parser fails with `SourceChangedError`
when row 2 is not this header, so a layout change fails the job instead
of loading a wrong table.

ISSNs are normalized (`XXXX-XXXX`) without a checksum filter: the sheet
is the authority and a typo'd ISSN must not drop a listed clone. The
integrity build (harvest/journal_integrity.py) matches journals on the
hijacked ISSN (issn_l or any variant ISSN) and, failing that, on the
normalized title.

Fixtures: `hijacked.csv` is a hand-written excerpt in the real layout
(preamble row, header row, data rows).
