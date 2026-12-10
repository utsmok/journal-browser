"""Typed models for Scimagojr export rows and parsed metrics (web-sources plan 3.2)."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ScimagoRow:
    """One row from a Scimagojr yearly CSV export."""

    rank: str
    sourceid: str
    title: str
    issn: str
    sjr: str
    quartile: str
    h_index: str
    extras: dict[str, str]
    raw: dict[str, str]


@dataclass(frozen=True)
class ScimagoMetrics:
    """Normalized scimagojr_metrics columns of one export row."""

    sjr: float | None
    best_quartile: str | None
    h_index: int | None
    extras: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "sjr": self.sjr,
            "best_quartile": self.best_quartile,
            "h_index": self.h_index,
            "extras": self.extras,
        }
