"""Batched OpenAlex-id to DOI resolution (trial home; the upstream shape
is a helper on bibliocanon's OpenAlex adapter).

The citation merge compares edges named by OpenAlex id (``referenced_works``)
with edges named by DOI (Crossref reference lists, OpenCitations), so one
side must be mapped. Batched ``select=id,doi`` calls answered 97% of 3,466
reference ids with 35 calls in the mapper trial (DESIGN.md, "Citations
from several sources").
"""

from collections.abc import Iterable
from typing import Any

#: OpenAlex accepts 100 OR values per filter call (bibliofabric MAX_OR_VALUES).
BATCH_SIZE = 100

_OPENALEX_URL_PREFIX = "https://openalex.org/"


def _bare_openalex_id(value: Any) -> str | None:
    """``https://openalex.org/W123`` or ``W123`` -> ``W123``; else None."""
    text = str(value).strip()
    if text.startswith(_OPENALEX_URL_PREFIX):
        text = text[len(_OPENALEX_URL_PREFIX) :]
    return text if text.startswith("W") and text[1:].isdigit() else None


async def doi_map(
    client: Any,
    openalex_ids: Iterable[str],
    *,
    batch_size: int = BATCH_SIZE,
) -> dict[str, str | None]:
    """Map OpenAlex work ids to bare DOIs in batches of one filter call.

    Returns one entry per id OpenAlex answered: the lowercase bare DOI, or
    None when OpenAlex names no DOI for the work. Ids OpenAlex does not
    know are absent from the result. ``client`` is a bibliofabric
    OpenAlexClient or anything whose ``works.batch_get`` is keyed by the
    normalized requested id.
    """
    ids = [bare for bare in (_bare_openalex_id(v) for v in openalex_ids) if bare]
    ids = list(dict.fromkeys(ids))
    if not ids:
        return {}
    works = await client.works.batch_get(ids, select=["id", "doi"], batch_size=batch_size)
    return {_bare_openalex_id(key) or key: _bare_doi(work) for key, work in works.items()}


def _bare_doi(work: Any) -> str | None:
    """The lowercase bare DOI of one OpenAlex work model, or None."""
    doi = getattr(work, "doi", None)
    if not doi:
        return None
    text = str(doi).strip().lower()
    prefix = "https://doi.org/"
    if text.startswith(prefix):
        text = text[len(prefix) :]
    return text or None
