"""Retraction Watch Hijacked Journal Checker: the downloadable sheet.

The checker's data is a public Google Sheet (linked from
retractionwatch.com/the-retraction-watch-hijacked-journal-checker and
abalkina.com); the CSV export of its data tab is the machine-readable
file this module loads. Preamble and header rows are positional: the
first sheet rows carry a donation note and the column labels.
"""

from .client import HIJACKED_CSV_URL, fetch_hijacked_sheet
from .models import HijackedEntry
from .parse import parse_hijacked_sheet

__all__ = ["HIJACKED_CSV_URL", "HijackedEntry", "fetch_hijacked_sheet", "parse_hijacked_sheet"]
