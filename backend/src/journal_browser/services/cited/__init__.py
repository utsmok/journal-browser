"""Cited-works dashboards: summary, publisher/journal/work lists, trend,
age profile, publisher drawer, and the CSV exports."""

from .age import age, age_csv
from .journals import journals, journals_csv
from .publishers import publisher_detail, publishers, publishers_csv, scenario
from .summary import summary
from .trend import trend, trend_csv
from .works import works, works_csv

__all__ = [
    "age",
    "age_csv",
    "journals",
    "journals_csv",
    "publisher_detail",
    "publishers",
    "publishers_csv",
    "scenario",
    "summary",
    "trend",
    "trend_csv",
    "works",
    "works_csv",
]
