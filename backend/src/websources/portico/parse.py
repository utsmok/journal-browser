"""Portico e-journal holdings workbook parsing: bytes to typed rows.

The file is a direct download, https://api.portico.org/holdings/e-journals.xlsx
(no auth; ~45k Details rows, regenerated continuously). The Details sheet
carries two banner rows above the real header, so the header is located by
content: a workbook whose header lost an expected column fails with
:class:`SourceChangedError` instead of parsing under wrong positions.
"""

import io
import re

from bibliofabric.ids import normalize_issn as _bf_normalize_issn
from openpyxl import load_workbook

from ..core import SourceChangedError
from .models import PorticoRow

#: The columns the harvest reads; anything else passes through.
COLUMNS = {"Publisher", "Title", "Print ISSN", "e-ISSN", "PCA", "Status", "Years"}

#: Sentinel the file uses for "this ISSN is not known".
NOT_APPLICABLE = "N/A"

_ISSN_RE = re.compile(r"\d{4}-\d{3}[\dX]", re.ASCII)
_ISSN_TOKEN_RE = re.compile(
    r"(?<!\d)\d{4}(?:\s*[-\u2013\u2014\u2212]\s*|\s)?\d{3}[\dXx](?![\dA-Za-z])",
    re.ASCII,
)
_DASH_RE = re.compile(r"[\u2013\u2014\u2212]")
_YEAR_RE = re.compile(r"\d{4}")
#: How many leading rows to scan for the header under the banners.
_HEADER_SCAN = 10


def _extract_issns(raw: object) -> tuple[str, ...]:
    """All ISSN-shaped tokens in a cell, normalized to XXXX-XXXX in cell
    order and deduplicated. Empty cells and ``N/A`` yield an empty tuple.
    No checksum filter: ``issn_map`` resolution filters unknown ISSNs."""
    if not isinstance(raw, str):
        return ()
    text = raw.strip()
    if text in {"", NOT_APPLICABLE}:
        return ()
    seen: dict[str, None] = {}
    for match in _ISSN_TOKEN_RE.finditer(text):
        token = _DASH_RE.sub("-", match.group(0))
        issn = _bf_normalize_issn(token)
        if _ISSN_RE.fullmatch(issn):
            seen[issn] = None
    return tuple(seen)


def year_span(text: object) -> tuple[int, int] | None:
    """(first, last) year mentioned in a Years cell; None when it names none."""
    if not isinstance(text, str):
        return None
    years = [int(y) for y in _YEAR_RE.findall(text)]
    return (min(years), max(years)) if years else None


def parse_holdings(data: bytes) -> list[PorticoRow]:
    """Parse the Details sheet into typed rows, banner rows and blanks
    skipped. Raises :class:`SourceChangedError` when the sheet or its
    header is gone."""
    wb = load_workbook(io.BytesIO(data), read_only=True)
    try:
        if "Details" not in wb.sheetnames:
            raise SourceChangedError("portico: workbook has no Details sheet")
        ws = wb["Details"]
        # The sheet's dimension record undercounts; force a full scan.
        ws.reset_dimensions()
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()

    header_index = None
    for i, row in enumerate(rows[:_HEADER_SCAN]):
        if row is None:
            continue
        names = {str(v).strip() for v in row if isinstance(v, str)}
        if names >= COLUMNS:
            header_index = i
            header = row
            break
    if header_index is None:
        raise SourceChangedError(f"portico: header lacks columns {sorted(COLUMNS)}")

    col = {name: header.index(name) for name in COLUMNS}
    out: list[PorticoRow] = []
    for row in rows[header_index + 1 :]:
        if not isinstance(row[col["Title"]], str) or not row[col["Title"]].strip():
            continue
        print_issns = _extract_issns(row[col["Print ISSN"]])
        e_issns = _extract_issns(row[col["e-ISSN"]])
        out.append(
            PorticoRow(
                publisher=_text(row[col["Publisher"]]),
                title=row[col["Title"]].strip(),
                print_issn=print_issns[0] if print_issns else None,
                e_issn=e_issns[0] if e_issns else None,
                pca=_text(row[col["PCA"]]),
                status=_text(row[col["Status"]]),
                years=_text(row[col["Years"]]),
                holdings=None,
                print_issns=print_issns,
                e_issns=e_issns,
            )
        )
    return out


def _text(value: object) -> str | None:
    """Cell text, stripped; the '-' placeholder stays verbatim."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None
