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

_ISSN_RE = re.compile(r"\d{4}-\d{3}[\dX]", re.ASCII)
_ISSN_TOKEN_RE = re.compile(
    r"(?<!\d)\d{4}(?:\s*[-\u2013\u2014\u2212]\s*|\s)?\d{3}[\dXx](?![\dA-Za-z])",
    re.ASCII,
)
_DASH_RE = re.compile(r"[\u2013\u2014\u2212]")


def _extract_issns(raw: str | None) -> tuple[str, ...]:
    """All ISSN-shaped tokens in a cell, normalized to XXXX-XXXX in sheet
    order and deduplicated. No checksum filter: the sheet is the authority,
    a typo'd ISSN must not drop a listed clone."""
    if not raw:
        return ()
    seen: dict[str, None] = {}
    for match in _ISSN_TOKEN_RE.finditer(raw):
        token = _DASH_RE.sub("-", match.group(0))
        issn = _bf_normalize_issn(token)
        if _ISSN_RE.fullmatch(issn):
            seen[issn] = None
    return tuple(seen)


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
        hijacked_issns = _extract_issns(row[3] if len(row) > 3 else None)
        original_issns = _extract_issns(row[5] if len(row) > 5 else None)
        entries.append(
            HijackedEntry(
                title=title,
                url=(row[2] if len(row) > 2 else "").strip() or None,
                issn=hijacked_issns[0] if hijacked_issns else None,
                original_title=(row[4] if len(row) > 4 else "").strip() or None,
                original_issn=original_issns[0] if original_issns else None,
                issns=hijacked_issns,
                original_issns=original_issns,
            )
        )
    return entries
