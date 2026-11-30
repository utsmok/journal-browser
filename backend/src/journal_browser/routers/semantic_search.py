"""/api/v1/{code}/search/works: search the institution's research by topic.

The search runs on OpenAlex's servers, costs 10 credits per call, and
answers at most once per second, so the endpoint sits behind the heavy
per-client rate limit and the daily budget reserve (the
``openalex_budget_ok`` helper under harvest/common.py; routers import it,
services may not)."""

import logging
import time
from typing import Annotated

from fastapi import APIRouter, Query

from ..deps import InstitutionDep, SessionDep
from ..harvest.common import openalex_budget_ok
from ..schemas import SemanticSearchResponse
from ..services.search import semantic as semantic_service

router = APIRouter(prefix="/search", tags=["search"])

logger = logging.getLogger(__name__)


@router.get("/works", response_model=SemanticSearchResponse)
async def search_institution_works(
    session: SessionDep,
    institution: InstitutionDep,
    q: Annotated[str, Query(min_length=2, max_length=512)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> SemanticSearchResponse:
    """Search the institution's research for one topic.

    OpenAlex ranks the results (embedding-based semantic scope) restricted
    to the institution's works; each result maps onto the stored works by
    OpenAlex id or DOI, and the venues of the matches aggregate into the
    journals list. Results cache for a day per query; a spent daily budget
    answers with an explanation instead of a search."""
    started = time.monotonic()
    budget_ok = await openalex_budget_ok("search_works")
    result = await semantic_service.scoped_work_search(
        session, institution, q, budget_ok=budget_ok, limit=limit
    )
    took = time.monotonic() - started
    if not result.get("cached"):
        # A paid (or refused) call is rare enough to log; cache hits stay quiet.
        logger.info(
            "search_works: q=%r scope=%s available=%s took=%.2fs",
            q,
            result.get("scope"),
            result.get("available"),
            took,
        )
    return SemanticSearchResponse(**result)
