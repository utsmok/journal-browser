# websources/doaj_changelog: DOAJ's withdrawn-journals change log

DOAJ publishes the change log as a Google Sheet ("Journals added and
removed", linked from blog.doaj.org). The current workbook
(`DOAJ_CHANGELOG_XLSX_URL`) is updated automatically and carries two
tabs: "Added" and "Withdrawn" (removals since February 2024, with the
reason from DOAJ's published vocabulary). The frozen 2014-2024 workbook
(`DOAJ_HISTORICAL_XLSX_URL`) keeps the earlier withdrawals on a tab of
the same name. Both withdrawn tabs load, full-replace, into
`doaj_withdrawals` (models/journal_integrity.py) via
`jobs/load_doaj_withdrawals.py`.

Both withdrawn tabs share the four columns `Journal Title`, `ISSN`,
`Date Removed (dd/mm/yyyy)`, `Reason` below a few preamble rows. The
parser locates the header row by its labels and fails with
`SourceChangedError` when it is gone. Date cells are spreadsheet dates
(serial numbers are converted as a fallback); rows without a parsable
ISSN or date are skipped, because nothing else can match a journal. The
current tab repeats some rows; the loader dedupes on
(issn, date, reason).

The machine-readable source has no per-record reason before 2014 and no
Web of Science Master Journal List changes (that file needs a free
login), so DOAJ withdrawals are the only delisting signal loaded.

Fixtures: `changelog.xlsx` is a hand-built minimal workbook in the real
layout (preamble rows, header row, data rows on a "Withdrawn" tab).
