"""Scimago export loader: parsing and format checks, no network.

scimagojr.com answers scripts with a bot challenge, so the yearly exports
are a manual download (decision 2 in docs/plans/web-sources-apis.md); the
procedure for a new year lives in DEPLOYMENT.md under "Manual and repair
jobs". Public surface: :func:`parse_export` (which rejects a file named
for a year its header does not cover), :func:`issn_candidates` and
:func:`metric_values`; the storage side stays in
``journal_browser.harvest.scimagojr``.
"""

from ..core import (
    SourceChangedError,
    WebsourceError,
)
from .models import ScimagoMetrics, ScimagoRow
from .parse import (
    COLUMNS,
    QUARTILES,
    issn_candidates,
    metric_values,
    parse_export,
)

__all__ = [
    "COLUMNS",
    "QUARTILES",
    "ScimagoMetrics",
    "ScimagoRow",
    "SourceChangedError",
    "WebsourceError",
    "issn_candidates",
    "metric_values",
    "parse_export",
]
