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
from collections import Counter
from datetime import date, datetime, timedelta

from bibliofabric.ids import normalize_issn as _bf_normalize_issn

from ..core import SourceChangedError
from .client import WITHDRAWN_TAB
from .models import DoajParseResult, SkippedRow, WithdrawnEntry

_ISSN_RE = re.compile(r"\d{4}-\d{3}[\dX]", re.ASCII)
_ISSN_TOKEN_RE = re.compile(
    r"(?<!\d)\d{4}(?:\s*[-\u2013\u2014\u2212]\s*|\s)?\d{3}[\dXx](?![\dA-Za-z])",
    re.ASCII,
)
_SHORT_ISSN_RE = re.compile(r"^\d{3}-\d{3}[\dXx]$", re.ASCII)
_DASH_RE = re.compile(r"[\u2013\u2014\u2212]")
_EDGE_JUNK_RE = re.compile(r"^[\s\ufeff\xa0]+|[\s\ufeff\xa0]+$")
_QUARTER_RE = re.compile(r"^Q([1-4]),?\s*(\d{4})$", re.ASCII | re.IGNORECASE)

#: Maximum number of skipped row samples retained in a parse report.
MAX_SKIPPED_SAMPLES = 10

#: The header labels any parsed tab must carry, positionally.
HEADER_LABELS = ("journal title", "issn", "date removed")


def _cell_str(value: object) -> str | None:
    """Cleaned text of one cell (whitespace, BOM, NBSP stripped); None when empty."""
    if value is None:
        return None
    text = _EDGE_JUNK_RE.sub("", str(value))
    return text or None


def _cell_date(value: object) -> date | None:
    """The cell as a date: datetime/date straight from openpyxl, Excel
    serial numbers converted, exact text dates and quarter strings parsed
    as fallbacks. None when the cell holds none of these."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 20_000 < value < 60_000:
        return date(1899, 12, 30) + timedelta(days=int(value))
    text = _cell_str(value)
    if text:
        for fmt in ("%d/%m/%Y", "%d-%B-%Y", "%d-%b-%Y", "%d/%m/%y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        quarter_match = _QUARTER_RE.fullmatch(text)
        if quarter_match:
            quarter = int(quarter_match.group(1))
            year = int(quarter_match.group(2))
            return date(year, (quarter - 1) * 3 + 1, 1)
    return None


def _extract_issns(raw: object) -> tuple[str, ...]:
    """All ISSN-shaped tokens in a cell, normalized to XXXX-XXXX in sheet
    order and deduplicated. No checksum filter: DOAJ is the authority, a
    typo must not drop a withdrawal."""
    if raw is None or isinstance(raw, bool):
        return ()
    if isinstance(raw, int):
        # 7+ digits only: an Excel-stripped leading zero. Smaller numbers
        # (years, date serials) zero-pad into fake ISSNs.
        if 1_000_000 <= raw <= 99_999_999:
            issn = _bf_normalize_issn(f"{raw:08d}")
            return (issn,) if _ISSN_RE.fullmatch(issn) else ()
        return ()
    if isinstance(raw, float):
        if raw.is_integer() and 1_000_000 <= raw <= 99_999_999:
            issn = _bf_normalize_issn(f"{int(raw):08d}")
            return (issn,) if _ISSN_RE.fullmatch(issn) else ()
        return ()
    text = _cell_str(raw)
    if not text:
        return ()
    normalized_dashes = _DASH_RE.sub("-", text)
    if _SHORT_ISSN_RE.fullmatch(normalized_dashes):
        issn = _bf_normalize_issn(f"0{normalized_dashes}")
        return (issn,) if _ISSN_RE.fullmatch(issn) else ()
    seen: dict[str, None] = {}
    for match in _ISSN_TOKEN_RE.finditer(text):
        token = _DASH_RE.sub("-", match.group(0))
        issn = _bf_normalize_issn(token)
        if _ISSN_RE.fullmatch(issn):
            seen[issn] = None
    return tuple(seen)


def parse_doaj_changelog_with_stats(data: bytes, tab: str = WITHDRAWN_TAB) -> DoajParseResult:
    """Parse every withdrawal with a parsable ISSN and date, fanning out
    multi-ISSN cells and recording structured drop telemetry."""
    from openpyxl import load_workbook

    book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    if tab not in book.sheetnames:
        raise SourceChangedError(f"doaj changelog: no {tab!r} tab in the workbook")
    sheet = book[tab]
    rows = sheet.iter_rows(values_only=True)
    header_at: int | None = None
    entries: list[WithdrawnEntry] = []
    skipped_by_reason: Counter[str] = Counter()
    sample_skipped: list[SkippedRow] = []

    def _record_skip(row_no: int, reason: str, cells: tuple[object, ...]) -> None:
        skipped_by_reason[reason] += 1
        if len(sample_skipped) < MAX_SKIPPED_SAMPLES:
            sample_skipped.append(
                SkippedRow(
                    row_number=row_no,
                    reason=reason,
                    title=_cell_str(cells[0]),
                    raw_issn=_cell_str(cells[1]),
                    raw_date=_cell_str(cells[2]),
                )
            )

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
        if all(_cell_str(cell) is None for cell in cells):
            continue
        if _cell_str(cells[1]) is None:
            _record_skip(row_no, "blank_issn", cells)
            continue
        issns = _extract_issns(cells[1])
        if not issns:
            _record_skip(row_no, "malformed_issn", cells)
            continue
        withdrawn_on = _cell_date(cells[2])
        if withdrawn_on is None:
            _record_skip(row_no, "unparsed_date", cells)
            continue
        title = _cell_str(cells[0])
        reason = _cell_str(cells[3])
        for issn in issns:
            entries.append(
                WithdrawnEntry(
                    issn=issn,
                    title=title,
                    withdrawn_on=withdrawn_on,
                    reason=reason,
                )
            )
    if header_at is None:
        raise SourceChangedError(f"doaj changelog: no {HEADER_LABELS} header row in {tab!r}")
    return DoajParseResult(
        entries=entries,
        skipped_count=sum(skipped_by_reason.values()),
        skipped_by_reason=dict(sorted(skipped_by_reason.items())),
        sample_skipped=sample_skipped,
    )


def parse_doaj_changelog(data: bytes, tab: str = WITHDRAWN_TAB) -> list[WithdrawnEntry]:
    """Every withdrawal with a parsable ISSN and date, sheet order kept.
    Duplicate sheet rows (the current tab repeats some rows) are kept;
    the loader dedupes."""
    return parse_doaj_changelog_with_stats(data, tab=tab).entries
