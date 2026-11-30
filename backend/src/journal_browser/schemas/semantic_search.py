"""Response schemas for the institution-scoped works search.

The search runs on OpenAlex's servers (embedding-based semantic scope or a
keyword scope) filtered to the institution's OpenAlex id; results map onto
the stored openalex_works rows by OpenAlex id and DOI. Every response
carries the attribution the frontend shows in the SourceNote, because the
work fields mix two origins: stored harvest fields and (for results the
store has not ingested yet) live OpenAlex fields.
"""

from typing import Literal

from pydantic import BaseModel, Field

from .common import Attribution


class SemanticWorkItem(BaseModel):
    """One matched work of the institution.

    title/year/cited_by_count come from the stored openalex_works row when
    the result mapped onto one (mapped_via set); for an unmapped result
    they come from the live OpenAlex payload, and venue fields are null.
    """

    w_id: str | None = None
    doi: str | None = None
    title: str
    year: int | None = None
    cited_by_count: int | None = None
    oa_status: str | None = None
    venue_issn_l: str | None = None
    venue_name: str | None = None
    # How the result joined the stored works: the OpenAlex id, the DOI, or
    # null when the store has no row for it yet.
    mapped_via: Literal["openalex_id", "doi"] | None = None
    in_pure: bool = False


class SemanticDealRef(BaseModel):
    """One deal covering an aggregated journal; minimal card fields."""

    publisher: str | None = None
    consortium: str | None = None
    status: str | None = None


class SemanticJournalItem(BaseModel):
    """One venue aggregated over the matched works.

    in_directory marks journals the /{code}/journals detail route can
    serve (an issn_l in the journals table); unlisted venues show a title
    only. work_count counts the matched works in this topic.
    """

    issn_l: str
    title: str | None = None
    work_count: int
    in_directory: bool = False
    deals: list[SemanticDealRef] = []


class SemanticSearchResponse(BaseModel):
    query: str
    # Scope actually used: "semantic", or the keyword fallback when
    # OpenAlex could not serve the semantic scope.
    scope: str
    fallback_used: bool = False
    # available=False responses carry no items; budget_exhausted and the
    # reason tell the frontend which message to show.
    available: bool = True
    budget_exhausted: bool = False
    reason: str | None = None
    # True when the response came from semantic_search_cache (the upstream
    # page was not re-fetched).
    cached: bool = False
    total: int | None = None
    unmapped: int = 0
    items: list[SemanticWorkItem] = Field(default_factory=list)
    journals: list[SemanticJournalItem] = Field(default_factory=list)
    attribution: Attribution
