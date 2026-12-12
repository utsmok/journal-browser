"""DOAJ change log: the journals withdrawn from DOAJ, with reason and date.

DOAJ publishes the change log as a Google Sheet ("DOAJ journals added and
removed", linked from blog.doaj.org); the xlsx export carries two tabs.
"Added" lists journals accepted since February 2024; "Withdrawn" lists
removals since February 2024 with the reason from DOAJ's published
vocabulary. The historical 2014-2024 withdrawals live in the first tab
("Added") of the older change-log sheet, which DOAJ froze when the current
one started. Both withdrawn tabs load; rows without a parsable ISSN are
skipped (nothing to match a journal on).
"""

from .client import DOAJ_CHANGELOG_XLSX_URL, WITHDRAWN_TAB, fetch_doaj_changelog
from .models import WithdrawnEntry
from .parse import parse_doaj_changelog

__all__ = [
    "DOAJ_CHANGELOG_XLSX_URL",
    "WITHDRAWN_TAB",
    "WithdrawnEntry",
    "fetch_doaj_changelog",
    "parse_doaj_changelog",
]
