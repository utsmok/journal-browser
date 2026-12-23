"""DataCite rung of the work-enrichment ladder.

The ladder in harvest.enrich is OpenAlex -> Crossref -> CERIF ISSN. This
module runs after it: every DOI both OpenAlex and Crossref missed goes to
doi.org's registration-agency route in one batched call, and the DOIs
DataCite registers (repository items: preprints, datasets, software, 4TU
outputs) get their DataCite record fetched.

The record lands in source_records (source "datacite", entity "work") and
confirms a work_identity row with source "datacite", matched_by "doi". A
DOI another agency registers gets a "missing" row instead, so the nightly
or weekly re-run never asks doi.org about it again. Resource type and
publisher fill works.work_type / works.publisher only where Pure left them
NULL; Pure's own values always win.

Runs as a separate job so harvest.enrich stays untouched: see
jobs/harvest_enrich_datacite.py, wired into source_wave.sh after enrich.
"""

import logging
import re
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..identifiers import normalize_doi as _normalize_doi
from ..ingest import IngestSession
from ..models import Work, WorkIdentity

_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")


def _is_doi(value: str) -> bool:
    return bool(_DOI_RE.match(_normalize_doi(value) or ""))


logger = logging.getLogger(__name__)

SOURCE = "datacite"
ENTITY_TYPE = "work"
FILTER_SET = "enrichment"
#: Rows between per-chunk commits, so a kill loses at most this slice.
COMMIT_EVERY = 50
#: DataCite answers carry resourceTypeGeneral values ("Text", "Dataset");
#: stored lowercase so they compare cleanly with Pure's type strings.
TYPE_FALLBACKS = {
    "text": "article",
    "journalarticle": "article",
    "conferencepaper": "conference paper",
    "preprint": "preprint",
    "dataset": "dataset",
    "software": "software",
}


def _works_without_identity(session: AsyncSession, institution_id: int, limit: int | None):
    """DOI works that OpenAlex, Crossref and this rung all still miss.

    Same shape as harvest.enrich._works_for_crossref (the module keeps its
    own copy: harvest siblings import in one direction only). An OpenAlex
    "missing" row (source_pk doi:...) does not count as a match.
    """
    no_openalex = ~exists(
        select(WorkIdentity.id).where(
            WorkIdentity.institution_id == institution_id,
            WorkIdentity.work_id == Work.pure_uuid,
            WorkIdentity.source == "openalex",
            WorkIdentity.source_pk.not_like("doi:%"),
        )
    )
    return (
        select(Work)
        .where(
            Work.institution_id == institution_id,
            Work.doi_normalized.is_not(None),
            no_openalex,
            ~exists(
                select(WorkIdentity.id).where(
                    WorkIdentity.institution_id == institution_id,
                    WorkIdentity.work_id == Work.pure_uuid,
                    WorkIdentity.source == "crossref",
                )
            ),
            ~exists(
                select(WorkIdentity.id).where(
                    WorkIdentity.institution_id == institution_id,
                    WorkIdentity.work_id == Work.pure_uuid,
                    WorkIdentity.source == SOURCE,
                )
            ),
        )
        .limit(limit)
    )


def _record_identity(
    session: AsyncSession,
    *,
    institution_id: int,
    work: Work,
    status: str,
    note: str | None,
) -> None:
    """One datacite identity row per work; reruns see none of them again."""
    session.add(
        WorkIdentity(
            institution_id=institution_id,
            source=SOURCE,
            source_pk=f"doi:{work.doi_normalized}",
            work_id=work.pure_uuid,
            matched_by="doi",
            confidence=1.0 if status == "confirmed" else None,
            status=status,
            note=note,
        )
    )


async def enrich_datacite(
    session: AsyncSession, institution_id: int, limit: int | None = None
) -> dict[str, int]:
    """Ask doi.org which agency registers each unresolved DOI, fetch the
    DataCite ones, and stamp every answered DOI so reruns stay bounded.

    A pass with nothing left to ask still opens and closes a run, because
    the freshness table dates this source by its last completed run."""
    from bibliofabric.datacite import DataCiteClient
    from bibliofabric.doi import DoiClient

    works = list(
        (await session.execute(_works_without_identity(session, institution_id, limit)))
        .scalars()
        .all()
    )
    stats: dict[str, int] = {
        "works": len(works),
        "datacite_hits": 0,
        "other_agency": 0,
        "unknown_doi": 0,
    }
    ingest = IngestSession(session)
    await ingest.start_run(
        SOURCE, ENTITY_TYPE, FILTER_SET, {"via": "doi_agencies"}, institution_id=institution_id
    )
    if not works:
        await ingest.finish_run("completed", dict(stats))
        await session.commit()
        return stats

    by_doi = {w.doi_normalized: w for w in works}
    malformed = sorted(d for d in by_doi if not _is_doi(d))
    if malformed:
        logger.warning("datacite enrichment: skipped %d malformed DOIs", len(malformed))
        stats["dois_rejected"] = len(malformed)
        for doi in malformed:
            _record_identity(
                session,
                institution_id=institution_id,
                work=by_doi[doi],
                status="missing",
                note="malformed DOI",
            )
            del by_doi[doi]

    mailto = _contact_email()
    async with DoiClient(mailto=mailto) as doi_client:
        answers = await doi_client.agencies(sorted(by_doi))
        datacite_dois = []
        for answer in answers:
            work = by_doi.get(answer.doi.lower())
            if work is None:
                continue
            if answer.agency is None:
                stats["unknown_doi"] += 1
                _record_identity(
                    session,
                    institution_id=institution_id,
                    work=work,
                    status="missing",
                    note=f"doi.org: {answer.status}",
                )
            elif answer.agency.lower() == "datacite":
                datacite_dois.append(answer.doi.lower())
            else:
                stats["other_agency"] += 1
                _record_identity(
                    session,
                    institution_id=institution_id,
                    work=work,
                    status="missing",
                    note=f"agency={answer.agency}",
                )

        if datacite_dois:
            async with DataCiteClient(mailto=mailto) as client:
                for n, doi in enumerate(datacite_dois, start=1):
                    record = await client.dois.get(doi)
                    work = by_doi[doi]
                    payload = record.model_dump(mode="json")
                    await ingest.ingest_record(f"doi:{doi}", payload)
                    _fill_type_and_publisher(work, record)
                    _record_identity(
                        session,
                        institution_id=institution_id,
                        work=work,
                        status="confirmed",
                        note=None,
                    )
                    stats["datacite_hits"] += 1
                    if n % COMMIT_EVERY == 0:
                        await ingest.commit()

    await ingest.finish_run("completed", dict(stats))
    await session.commit()
    return stats


def by_doi_get(works: list[Work], doi: str) -> Work:
    """The work whose DOI matches, for the malformed-DOI row that lost its
    dict entry. A malformed DOI always came from a works row, so a miss is
    a bug and surfaces as an AttributeError."""
    return next(w for w in works if w.doi_normalized == doi)


def _fill_type_and_publisher(work: Work, record: Any) -> None:
    """Fill the gaps Pure left; never overwrite a stored value."""
    if work.work_type is None:
        raw = record.resource_type
        if raw:
            work.work_type = TYPE_FALLBACKS.get(raw.lower(), raw.lower())
    if work.publisher is None:
        publisher = record.publisher
        name = getattr(publisher, "name", None) or publisher
        if name:
            work.publisher = str(name)


def _contact_email() -> str | None:
    from ..config import get_settings

    return get_settings().contact_email or None
