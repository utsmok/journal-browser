"""Datasets and software for one author's profile section.

The section joins the author's exact-ORCID creator edges to the
research_outputs canon and attaches the institutional works Scholexplorer
links to each output, so the UI can show "this paper's dataset" next to
the record. Every row carries its `source`, and the frontend wraps the
section in SourceNote popups fed by the limitation codes seeded with
migration 0010.
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Institution,
    ResearchOutput,
    ResearchOutputAuthor,
    Work,
    WorkResearchLink,
)


async def author_research_outputs(
    session: AsyncSession, institution: Institution, pure_uuid: str
) -> list[dict[str, Any]]:
    """The author's datasets and software, with their linked works."""
    outputs = (
        await session.execute(
            select(
                ResearchOutput.doi,
                ResearchOutput.title,
                ResearchOutput.item_type,
                ResearchOutput.source,
                ResearchOutput.publisher,
                ResearchOutput.publication_year,
                ResearchOutput.landing_url,
            )
            .join(
                ResearchOutputAuthor,
                ResearchOutputAuthor.output_doi == ResearchOutput.doi,
            )
            .where(
                ResearchOutputAuthor.institution_id == institution.id,
                ResearchOutputAuthor.author_pure_uuid == pure_uuid,
                # The section lists datasets and software; rows an earlier
                # harvest typed "other" stay out of it.
                ResearchOutput.item_type.in_(("dataset", "software")),
            )
            .order_by(ResearchOutput.publication_year.desc().nulls_last(), ResearchOutput.title)
        )
    ).all()
    if not outputs:
        return []

    links = (
        await session.execute(
            select(
                WorkResearchLink.output_doi,
                Work.pure_uuid,
                Work.title,
                Work.year,
                Work.doi_normalized,
            )
            .join(
                Work,
                (Work.institution_id == WorkResearchLink.institution_id)
                & (Work.pure_uuid == WorkResearchLink.work_pure_uuid),
            )
            .where(
                WorkResearchLink.institution_id == institution.id,
                WorkResearchLink.output_doi.in_([row.doi for row in outputs]),
            )
            .order_by(Work.year.desc().nulls_last())
        )
    ).all()

    works_by_doi: dict[str, list[dict[str, Any]]] = {}
    for row in links:
        works_by_doi.setdefault(row.output_doi, []).append(
            {
                "pure_uuid": row.pure_uuid,
                "title": row.title,
                "year": row.year,
                "doi": row.doi_normalized,
            }
        )

    return [
        {
            "doi": row.doi,
            "title": row.title,
            "item_type": row.item_type,
            "source": row.source,
            "publisher": row.publisher,
            "publication_year": row.publication_year,
            "landing_url": row.landing_url,
            "works": works_by_doi.get(row.doi, []),
        }
        for row in outputs
    ]
