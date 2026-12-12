"""DOAJ change log parsing: workbook bytes to withdrawal records.

Both change-log workbooks keep their withdrawn journals on a "Withdrawn"
tab with the same four columns (Journal Title, ISSN, Date Removed,
Reason) below a few preamble rows, so the parser locates the header row
by its labels instead of a fixed position and fails loudly
(SourceChangedError) when the layout changes. Date cells are real
spreadsheet dates; DOAJ's published reason is free text.
"""

import io
import re
from datetime import date, datetime, timedelta

from bibliofabric.ids import normalize_issn as _bf_normalize_issn

from ..core import SourceChangedError
from .client import WITHDRAWN_TAB
from .models import WithdrawnEntry

_ISSN_RE = r"\d{4}-\d{3}[\dXx]"

#: The header labels any parsed tab must carry, positionally.
HEADER_LABELS = ("journal title", "issn", "date removed")


def _cell_str(value: object) -> str | None:
    """Stripped text of one cell; None when empty."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _cell_date(value: object) -> date | None:
    """The cell as a date: datetime/date straight from openpyxl, Excel
    serial numbers converted, text parsed as a fallback. None when the
    cell holds neither (the row is skipped, no date means no event)."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and 20_000 < value < 60_000:
        return date(1899, 12, 30) + timedelta(days=int(value))
    text = _cell_str(value)
    if text:
        for fmt in ("%d/%m/%Y", "%d-%B-%Y", "%d-%b-%Y", "%d/%m/%y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    return None


def _normalize_issn(raw: object) -> str | None:
    """Normalized XXXX-XXXX form; None when not ISSN-shaped. No checksum
    filter: DOAJ is the authority, a typo must not drop a withdrawal."""
    text = _cell_str(raw)
    if not text:
        return None
    issn = _bf_normalize_issn(text)
    return issn if re.fullmatch(_ISSN_RE, issn) else None


def parse_doaj_changelog(data: bytes, tab: str = WITHDRAWN_TAB) -> list[WithdrawnEntry]:
    """Every withdrawal with a parsable ISSN and date, sheet order kept.
    Duplicate sheet rows (the current tab repeats some rows) are kept;
    the loader dedupes."""
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    if tab not in book.sheetnames:
        raise SourceChangedError(f"doaj changelog: no {tab!r} tab in the workbook")
    sheet = book[tab]
    rows = sheet.iter_rows(values_only=True)
    header_at: int | None = None
    entries: list[WithdrawnEntry] = []
    for row_no, row in enumerate(rows, start=1):
        cells = tuple(row[:4]) + ("",) * (4 - len(row[:4]))
        lowered = [(cell or "").strip().lower() if isinstance(cell, str) else "" for cell in cells]
        if header_at is None:
            if (
                lowered[0] == HEADER_LABELS[0]
                and lowered[1] == HEADER_LABELS[1]
                and (lowered[2].startswith(HEADER_LABELS[2]))
            ):
                header_at = row_no
            continue
        issn = _normalize_issn(cells[1])
        withdrawn_on = _cell_date(cells[2])
        if not issn or withdrawn_on is None:
            continue
        entries.append(
            WithdrawnEntry(
                issn=issn,
                title=_cell_str(cells[0]),
                withdrawn_on=withdrawn_on,
                reason=_cell_str(cells[3]),
            )
        )
    if header_at is None:
        raise SourceChangedError(f"doaj changelog: no {HEADER_LABELS} header row in {tab!r}")
    return entries
