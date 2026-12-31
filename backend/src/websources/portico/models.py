"""Typed models for Portico e-journal holdings rows (web-sources plan 3.2)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class PorticoRow:
    """One Details-sheet row: one title's content set as Portico holds it.

    ``status`` is Portico's own vocabulary ("preserved" = content processed
    into the archive, "queued" = committed but nothing processed yet);
    ``years`` is the raw Years cell ("2014-2026", "-" for queued titles).
    """

    publisher: str | None
    title: str | None
    print_issn: str | None
    e_issn: str | None
    pca: str | None
    status: str | None
    years: str | None
    holdings: str | None
    print_issns: tuple[str, ...] = ()
    e_issns: tuple[str, ...] = ()
