"""Hijacked Journal Checker row values."""

from dataclasses import dataclass


@dataclass(frozen=True)
class HijackedEntry:
    """One sheet row: the hijacked clone and the journal it impersonates."""

    title: str
    url: str | None
    issn: str | None
    original_title: str | None
    original_issn: str | None
    issns: tuple[str, ...] = ()
    original_issns: tuple[str, ...] = ()
