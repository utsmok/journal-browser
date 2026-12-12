"""Bibliodiversity response schemas (services/bibliodiversity.py)."""

from pydantic import BaseModel


class BibliodiversityShare(BaseModel):
    """One work-weighted row of a publisher type or country breakdown.

    Shares divide by the works resolved to a store journal with a known
    publisher, so rows plus the unknown row sum to 1."""

    value: str
    works: int
    share: float


class SubjectDiversity(BaseModel):
    """Shannon (natural log) and Gini-Simpson diversity over the
    subfield distribution of the window's works."""

    shannon: float | None = None
    simpson: float | None = None
    subfields: int = 0


class BibliodiversityResponse(BaseModel):
    """The institution's publishing-portfolio indicators.

    Every share divides by `venue_works`: the window's works that
    resolved to a journal in the store with a known publisher. `works`
    is the whole window population, kept visible so the share of output
    the indicators could not resolve is always derivable."""

    window_start: int
    window_end: int
    works: int
    venue_works: int
    # The small-publisher cutoff, served with the share so the
    # definition travels with the number (see
    # services/bibliodiversity.SMALL_PUBLISHER_JOURNALS).
    small_publisher_journals: int
    diamond_share: float
    non_english_share: float
    unknown_language_share: float
    small_publisher_share: float
    publisher_types: list[BibliodiversityShare] = []
    publisher_countries: list[BibliodiversityShare] = []
    subject_diversity: SubjectDiversity | None = None
