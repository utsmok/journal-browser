"""The stored raw-payload re-check of the venue discrepancy listing.

jobs/verify_discrepancies.py re-derives every listed disagreement from
the stored source payloads and writes the outcome as one JSON artifact
under the landing dir; this module reads it for the public discrepancies
page (the opindx precedent: slow jobs store their page as JSON, the
endpoint reads the file). A JSON artifact fits because the report is job
output, not relational state: one writer, one reader, no joins, and it
needs no migration. Rows whose status is not ``confirmed`` stay off the
public page; the summary explains them.
"""

from pathlib import Path

from ..config import get_settings
from ..schemas import DiscrepancyVerificationOut

_cached: tuple[float, int, DiscrepancyVerificationOut | None] | None = None


def verification_path() -> Path:
    return Path(get_settings().landing_dir) / "verification" / "discrepancies_verification.json"


def load_verification() -> DiscrepancyVerificationOut | None:
    """The stored re-check; None before the job's first run. Keyed on the
    file's mtime and size so a new run replaces the served rows without a
    restart."""
    global _cached
    path = verification_path()
    if not path.exists():
        return None
    stat = path.stat()
    if _cached is not None and _cached[:2] == (stat.st_mtime_ns, stat.st_size):
        return _cached[2]
    parsed = DiscrepancyVerificationOut.model_validate_json(path.read_bytes())
    _cached = (stat.st_mtime_ns, stat.st_size, parsed)
    return parsed
