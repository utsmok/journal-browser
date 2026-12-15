"""Seed import and reference matching (stage 1).

Ids (DOI, PMID, PMCID, arXiv, OpenAlex, Semantic Scholar) resolve
through ``works.lookup`` at the full tier and become core papers.
Pasted references and titles match through Crossref
``query.bibliographic`` and OpenAlex title search; bibliofabric's
``references.matching`` scores the candidates (title 0.6, authors 0.25,
year 0.15, floors 0.55 title / 0.75 total). A score at or above 0.95
matches without the user, 0.85 to 0.95 asks for confirmation
(DESIGN.md, "Adding seeds").
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from bibliofabric.references.fields import (
    crossref_fields,
    openalex_fields,
    reference_fields,
)
from bibliofabric.references.matching import accepts, score, title_similarity
from bibliofabric.references.models import ReferenceInput
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models import Institution, OpenalexWork, Work, WorkPureAuthor
from . import clients, projects, works

logger = logging.getLogger(__name__)

#: bibliofabric matching floors: the library gates a candidate at score
#: 0.75 with title 0.55; 0.95 imports without asking, 0.85 asks first.
AUTO_MATCH_SCORE = 0.95
CONFIRM_SCORE = 0.85

_MAX_REFERENCES = 25

_CANDIDATE_FIELDS = [
    "id",
    "doi",
    "title",
    "publication_year",
    "authorships",
    "primary_location",
]


#: Pure picker: rows returned per author search.
_PURE_LIMIT = 50


async def search_pure(
    session: AsyncSession, institution: Institution | None, author: str
) -> dict[str, Any]:
    """The institution's Pure works whose Pure author name matches the
    query, newest first, with the OpenAlex id the database holds for
    them (via the DOI, so works without a DOI answer null and import by
    DOI instead)."""
    if institution is None:
        return {"institution": None, "rows": []}
    needle = f"%{author.strip()}%"
    result = await session.execute(
        select(Work, WorkPureAuthor.first_names, WorkPureAuthor.family_names)
        .join(
            WorkPureAuthor,
            (WorkPureAuthor.institution_id == Work.institution_id)
            & (WorkPureAuthor.work_pure_uuid == Work.pure_uuid),
        )
        .where(
            Work.institution_id == institution.id,
            Work.retired_at.is_(None),
            or_(
                WorkPureAuthor.family_names.ilike(needle),
                WorkPureAuthor.first_names.ilike(needle),
            ),
        )
        .order_by(Work.year.desc(), Work.norm_title)
        .limit(_PURE_LIMIT * 2)
    )
    by_uuid: dict[str, dict[str, Any]] = {}
    for work, first, family in result.all():
        if work.pure_uuid in by_uuid:
            continue
        by_uuid[work.pure_uuid] = {
            "pure_uuid": work.pure_uuid,
            "title": work.title,
            "year": work.year,
            "doi": work.doi_normalized,
            "work_type": work.work_type,
            "openalex_id": None,
            "author": " ".join(part for part in (first, family) if part),
        }
    dois = sorted({row["doi"] for row in by_uuid.values() if row["doi"]})
    if dois:
        openalex_rows = await session.execute(
            select(OpenalexWork.doi_normalized, func.min(OpenalexWork.w_id))
            .where(
                OpenalexWork.institution_id == institution.id,
                OpenalexWork.doi_normalized.in_(dois),
            )
            .group_by(OpenalexWork.doi_normalized)
        )
        w_id_of_doi = dict(openalex_rows.all())
        for row in by_uuid.values():
            row["openalex_id"] = w_id_of_doi.get(row["doi"])
    rows = sorted(by_uuid.values(), key=lambda row: (-(row["year"] or 0), row["title"]))
    return {"institution": institution.code, "rows": rows[:_PURE_LIMIT]}


async def import_ids(session: AsyncSession, project: Any, ids: list[str]) -> dict[str, Any]:
    """Resolve seed ids to works (full tier) and mark them core.

    Returns one report row per id that resolved, plus the ids that
    matched nothing. Unknown ids stay out of the project so a typo in a
    pasted list cannot create junk rows."""
    resolved = await works.lookup(session, ids, tier="full", settings=project.settings)
    rows = await works.get_works(session, sorted(set(resolved.values())))
    titles = {row.id: row.title for row in rows}
    for work_id in sorted(set(resolved.values())):
        await projects.set_state(
            session,
            project.id,
            work_id,
            "core",
            provenance=[{"via": "seed", "at": _now_iso()}],
            round=0,
        )
    imported = [
        {"requested": raw, "work_id": work_id, "title": titles.get(work_id)}
        for raw, work_id in resolved.items()
    ]
    return {
        "imported": imported,
        "unmatched": [raw for raw in ids if raw not in resolved],
    }


async def match_references(references: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Best candidate per pasted reference with the match decision.

    One Crossref ``query.bibliographic`` call and one OpenAlex
    ``title_and_abstract.search`` call per reference, both concurrent.
    ``status`` is ``auto`` (import without asking), ``confirm`` (the user
    decides), or ``none``. Candidate works are not stored here; the
    frontend imports the confirmed OpenAlex ids through seed import."""
    references = references[:_MAX_REFERENCES]
    crossref = await clients.crossref()
    openalex = await clients.openalex()
    tasks = [_match_one(crossref, openalex, reference) for reference in references]
    return list(await asyncio.gather(*tasks))


async def _match_one(crossref: Any, openalex: Any, reference: dict[str, Any]) -> dict[str, Any]:
    """Match one reference against both sources and score the union."""
    title = (reference.get("title") or "").strip()
    if not title:
        return {**reference, "status": "none", "score": 0.0, "candidates": []}
    claimed = reference_fields(
        ReferenceInput(
            doi=(reference.get("doi") or "").lower() or None,
            title=title,
            authors=tuple(reference.get("authors") or []),
            year=reference.get("year"),
        )
    )
    crossref_task = _search_crossref(crossref, title)
    openalex_task = _search_openalex(openalex, title)
    crossref_rows, openalex_rows = await asyncio.gather(
        crossref_task, openalex_task, return_exceptions=True
    )
    candidates: list[dict[str, Any]] = []
    for source, rows in (("crossref", crossref_rows), ("openalex", openalex_rows)):
        if isinstance(rows, BaseException):
            logger.warning("reference search failed on %s: %s", source, rows)
            continue
        for row in rows:
            found = crossref_fields(row) if source == "crossref" else openalex_fields(row)
            candidate_score = score(claimed, found)
            title_score = title_similarity(claimed.title or "", found.title or "")
            if not accepts(candidate_score, title_score) or candidate_score < CONFIRM_SCORE:
                continue
            candidates.append(
                {
                    "source": source,
                    "score": round(candidate_score, 4),
                    "openalex_id": getattr(row, "id", None) if source == "openalex" else None,
                    "doi": found.doi,
                    "title": found.title,
                    "year": found.year,
                    "authors": list(found.authors),
                }
            )
    candidates.sort(key=lambda candidate: candidate["score"], reverse=True)
    best = candidates[0] if candidates else None
    status = "none"
    if best is not None:
        if best["score"] >= AUTO_MATCH_SCORE:
            status = "auto"
        elif best["score"] >= CONFIRM_SCORE:
            status = "confirm"
    return {
        "requested": {
            "title": title,
            "authors": list(claimed.authors),
            "year": claimed.year,
        },
        "status": status,
        "score": best["score"] if best else 0.0,
        "candidates": candidates[:3],
    }


async def _search_crossref(client: Any, title: str) -> list[Any]:
    page = await client.works.search(params={"query.bibliographic": title}, page_size=5)
    return list(page.results)


async def _search_openalex(client: Any, title: str) -> list[Any]:
    from bibliofabric.openalex.filters import WorksFilters

    page = await client.works.search(
        WorksFilters(title_and_abstract_search=title),
        page_size=5,
        select=_CANDIDATE_FIELDS,
    )
    return list(page.results)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()
