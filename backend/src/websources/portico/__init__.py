"""Portico holdings loader: parsing and format checks, no network.

api.portico.org serves the e-journal holdings workbook as a direct
download (no auth, no API), so there is no client: the harvest fetches the
file through the generic download helpers and parses it here. Public
surface: :func:`parse_holdings` (which rejects a workbook whose Details
header lost an expected column) and :func:`year_span`; the storage side
stays in ``journal_browser.harvest.preservation``.
"""

from ..core import (
    SourceChangedError,
    WebsourceError,
)
from .models import PorticoRow
from .parse import COLUMNS, NOT_APPLICABLE, parse_holdings, year_span

__all__ = [
    "COLUMNS",
    "NOT_APPLICABLE",
    "PorticoRow",
    "SourceChangedError",
    "WebsourceError",
    "parse_holdings",
    "year_span",
]
