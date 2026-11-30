"""One rendered citation for a work DOI (copy-citation endpoint).

/api/v1/{inst}/works/citation: the DOI must belong to this
institution's canonical works or its OpenAlex store; doi.org answers
the metadata (content negotiation), services.citation_format renders
the style, and the answer is cached in work_citation_cache. The
response carries a source field, so the frontend's SourceNote can name
doi.org.
"""

import logging
from typing import Annotated, Any, Literal

from bibliofabric.exceptions import APIError, NotFoundError
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_session
from ..deps import InstitutionDep
from ..identifiers import normalize_doi
from ..models import OpenalexWork, Work
from ..services import citation_format

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/works", tags=["works"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]


@router.get("/citation")
async def work_citation(
    session: SessionDep,
    institution: InstitutionDep,
    doi: Annotated[
        str,
        Query(min_length=6, max_length=200, description="Bare or doi.org-prefixed DOI"),
    ],
    style: Literal["apa", "bibtex"] = "apa",
) -> dict[str, Any]:
    """A copyable citation for one DOI of this institution's works,
    rendered from doi.org's CSL metadata. Styles: `apa` (an APA-like
    reference line) and `bibtex`."""
    norm = normalize_doi(doi)
    if norm is None or "/" not in norm:
        raise HTTPException(status_code=422, detail="not a DOI")
    known = await session.scalar(
        select(Work.pure_uuid).where(
            Work.institution_id == institution.id,
            Work.doi_normalized == norm,
        )
    ) or await session.scalar(
        select(OpenalexWork.w_id).where(
            OpenalexWork.institution_id == institution.id,
            OpenalexWork.doi_normalized == norm,
        )
    )
    if known is None:
        raise HTTPException(status_code=404, detail="unknown DOI")
    try:
        citation = await citation_format.citation_for_doi(session, norm, style)
    except NotFoundError:
        raise HTTPException(404, detail="doi.org has no metadata for this DOI") from None
    except APIError as exc:
        logger.warning("work_citation: doi.org failed for %s", norm)
        raise HTTPException(502, detail="doi.org did not answer with metadata") from exc
    if citation is None:
        raise HTTPException(status_code=404, detail="doi.org has no metadata for this DOI")
    await session.commit()
    return {"doi": norm, "style": style, "citation": citation, "source": "doi.org"}
