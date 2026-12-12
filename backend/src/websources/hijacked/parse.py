"""Hijacked Journal Checker sheet parsing: bytes to entry values.

The export has two preamble rows before the header: row 1 is a note
(created/updated dates, donation request), row 2 carries the column
labels. Parsing fails loudly (SourceChangedError) when the header row is
not where it belongs, so a sheet layout change never loads a wrong table.
"""

import csv
import io
import re

from bibliofabric.ids import normalize_issn as _bf_normalize_issn

from ..core import SourceChangedError
from .models import HijackedEntry

#: Row (1-based) that carries the column labels.
HEADER_ROW = 2

_EXPECTED_HEADER = [
    "",
    "Hijacked Journal Title",
    "URL (Hijacked)",
    "ISSN (Hijacked)",
    "Original journal",
    "ISSN (Original)",
    " URL (Original Journal)",
]

_ISSN_RE = r"\d{4}-\d{3}[\dXx]"


def _normalize_issn(raw: str | None) -> str | None:
    """Normalized XXXX-XXXX form; None when not ISSN-shaped (some sheet
    ISSNs carry stray text). No checksum filter: the sheet is the
    authority, a typo'd ISSN must not drop a listed clone."""
    if not raw:
        return None
    issn = _bf_normalize_issn(raw.strip())
    return issn if re.fullmatch(_ISSN_RE, issn) else None


def parse_hijacked_sheet(data: bytes) -> list[HijackedEntry]:
    """Every listed clone, sheet order kept; rows without a title are
    skipped (trailing empties)."""
    text = data.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    if len(rows) < HEADER_ROW + 1 or [
        cell.strip() for cell in rows[HEADER_ROW - 1][: len(_EXPECTED_HEADER)]
    ] != [cell.strip() for cell in _EXPECTED_HEADER]:
        raise SourceChangedError("hijacked sheet: header row 2 does not match the known layout")
    entries: list[HijackedEntry] = []
    for row in rows[HEADER_ROW:]:
        title = (row[1] if len(row) > 1 else "").strip()
        if not title:
            continue
        entries.append(
            HijackedEntry(
                title=title,
                url=(row[2] if len(row) > 2 else "").strip() or None,
                issn=_normalize_issn(row[3] if len(row) > 3 else None),
                original_title=(row[4] if len(row) > 4 else "").strip() or None,
                original_issn=_normalize_issn(row[5] if len(row) > 5 else None),
            )
        )
    return entries
