"""Fetching the Hijacked Journal Checker sheet export.

The sheet is a plain web file, not an API. The bytes land in the
landing store through the injected ``Fetcher`` (journal_browser injects
one that saves every document; tests inject one that reads fixtures),
so this module only names the URL and the document ref.
"""

from ..core import Fetcher, RawPayload, ResourceRef

#: CSV export of the checker's data tab (gid of that tab).
HIJACKED_CSV_URL = (
    "https://docs.google.com/spreadsheets/d/1ak985WGOgGbJRJbZFanoktAN_UFeExpE"
    "/export?format=csv&gid=5255084"
)

#: ResourceRef key/kind the landing store records the file under.
REF = ResourceRef(url=HIJACKED_CSV_URL, key="hijacked", kind="sheet")


async def fetch_hijacked_sheet(fetcher: Fetcher) -> RawPayload:
    """Fetch the sheet export through the injected fetcher."""
    return await fetcher(REF)
