"""DOAJ change log row values."""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class WithdrawnEntry:
    """One withdrawal: ISSN (normalized), date, and DOAJ's reason."""

    issn: str
    title: str | None
    withdrawn_on: date
    reason: str | None
