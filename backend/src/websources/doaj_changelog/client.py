"""Fetching the DOAJ change log xlsx export.

A plain web file, not an API: fetched through the injected ``Fetcher``
like every websource, so the production run lands the bytes in the
landing store and tests read fixtures.
"""

from ..core import Fetcher, RawPayload, ResourceRef

#: xlsx export of the current change log ("Journals added and removed";
#: the CSV export serves only the first tab, so the workbook is fetched).
DOAJ_CHANGELOG_XLSX_URL = (
    "https://docs.google.com/spreadsheets/d/1Kv3MbgFSgtSDnEGkA2JacrSjunRu0umHeZCtcMeqO5E"
    "/export?format=xlsx"
)

#: Tab listing removals since February 2024.
WITHDRAWN_TAB = "Withdrawn"

#: xlsx export of the frozen 2014-2024 change log (its first tab holds the
#: historical withdrawals; see parse.DOAJ_HISTORICAL_TABS).
DOAJ_HISTORICAL_XLSX_URL = (
    "https://docs.google.com/spreadsheets/d/183mRBRqs2jOyP0qZWXN8dUd02D4vL0Mov_kgYF8HORM"
    "/export?format=xlsx"
)

REF = ResourceRef(url=DOAJ_CHANGELOG_XLSX_URL, key="changelog", kind="workbook")
HISTORICAL_REF = ResourceRef(
    url=DOAJ_HISTORICAL_XLSX_URL, key="changelog-historical", kind="workbook"
)


async def fetch_doaj_changelog(fetcher: Fetcher, historical: bool = False) -> RawPayload:
    """Fetch one of the two change log workbooks through the injected fetcher."""
    return await fetcher(HISTORICAL_REF if historical else REF)
