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


@dataclass(frozen=True)
class SkippedRow:
    """One unparsed workbook row captured for structured drop telemetry."""

    row_number: int
    reason: str
    title: str | None
    raw_issn: str | None
    raw_date: str | None


@dataclass(frozen=True)
class DoajParseResult:
    """Parsed withdrawal entries together with structured drop telemetry."""

    entries: list[WithdrawnEntry]
    skipped_count: int
    skipped_by_reason: dict[str, int]
    sample_skipped: list[SkippedRow]
