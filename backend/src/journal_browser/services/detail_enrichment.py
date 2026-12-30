"""Detail enrichment: raw OpenAlex source/works rows + OpenAIRE match counts.

The journal works list, institution metrics, and the venue source card
read plain indexed columns / one small payload row. The works list serves
the same population the stats count — the works table (Pure canonical,
windowed, journal output types only) — so the search card, the detail
totals, and the publications tab always describe one number; the
openalex_works store joins in per DOI only as enrichment (citations,
FWCI, retraction, most-open OA record), never as the population.
"""

from typing import Any

from sqlalchemy import Integer, bindparam, case, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from ..config import normalize_work_type
from ..identifiers import registrable_host
from ..models import (
    AiPolicy,
    Author,
    Institution,
    OpenaireEnriched,
    OpenaireWorkFacts,
    OpenaireWorkLink,
    OpenalexWork,
    SourceRecord,
    Work,
    WorkCitationCount,
    WorkFullText,
    WorkPureAuthor,
    WorkRetraction,
)
from ..queries import oa_openness_desc, work_type_not_excluded
from ..schemas import AiPolicyOut
from . import ut_metadata
from .works_query import work_year_window

OPENALEX_URL = "https://openalex.org"

#: One works-table row plus the store enrichment columns for its DOI.
_WORK_COLUMNS = (
    Work.pure_uuid,
    Work.doi_normalized,
    Work.title,
    Work.year,
    Work.work_type,
    Work.oa_status,
)


async def _venue_work_rows(
    session: AsyncSession,
    issn_l: str,
    institution: Institution,
    year_range: tuple[int, int] | None = None,
) -> list[Any]:
    """The stats population: this institution's Pure canonical works for
    the journal inside the publication-year window (or the explicit clamped
    range the search card filters by), retired dropped,
    never-journal-output types excluded — the exact write_pure_canon_stats
    row set (and therefore journal_flags.works_count, the search card)."""
    return list(
        (
            await session.execute(
                select(*_WORK_COLUMNS)
                .where(
                    Work.institution_id == institution.id,
                    Work.journal_issn_l == issn_l,
                    Work.retired_at.is_(None),
                    *work_year_window(institution, year_range),
                    work_type_not_excluded(Work.work_type),
                )
                .order_by(Work.pure_uuid)
            )
        ).all()
    )


async def _store_by_doi(
    session: AsyncSession, institution_id: int, dois: list[str]
) -> dict[str, OpenalexWork]:
    """Most-open store row per DOI (ties keep the lowest W-id) — the
    merged-profile dedupe works_for_journal used to apply, applied to the
    enrichment join so one Pure work still yields one list item."""
    if not dois:
        return {}
    rows = (
        await session.execute(
            select(OpenalexWork)
            .where(
                OpenalexWork.institution_id == institution_id,
                OpenalexWork.doi_normalized.in_(dois),
            )
            .options(
                load_only(
                    OpenalexWork.institution_id,
                    OpenalexWork.w_id,
                    OpenalexWork.doi_normalized,
                    OpenalexWork.cited_by_count,
                    OpenalexWork.oa_status,
                    OpenalexWork.fwci,
                    OpenalexWork.is_retracted,
                    OpenalexWork.work_type,
                )
            )
            .order_by(oa_openness_desc(OpenalexWork.oa_status), OpenalexWork.w_id)
        )
    ).scalars()
    out: dict[str, OpenalexWork] = {}
    for row in rows:
        if row.doi_normalized is not None:
            out.setdefault(row.doi_normalized, row)
    return out


def _work_item(
    row: Any,
    store: OpenalexWork | None,
    citations: WorkCitationCount | None = None,
    retraction: WorkRetraction | None = None,
    fulltext: WorkFullText | None = None,
) -> dict[str, Any]:
    """Tab item from a works-table row; store columns enrich when the DOI
    matched (id/url/type/oa_status stay OpenAlex's, as before). doi keeps
    the payload path's URL form. On rows with no store row the citation
    count falls back to the OpenCitations count, labeled by
    citation_count_source — the two counts never blend. The retraction
    notice and Europe PMC ids ride their per-DOI signal rows."""
    doi = row.doi_normalized
    if store is not None:
        cited_by = store.cited_by_count or 0
        citation_source = "openalex"
    elif citations is not None:
        cited_by = citations.citation_count
        citation_source = "opencitations"
    else:
        cited_by = 0
        citation_source = None
    return {
        "id": store.w_id if store else None,
        "url": f"{OPENALEX_URL}/{store.w_id}" if store and store.w_id else None,
        "doi": f"https://doi.org/{doi}" if doi else None,
        "title": row.title,
        "year": row.year,
        "oa_status": (store.oa_status if store and store.oa_status else None) or row.oa_status,
        "fwci": store.fwci if store else None,
        "cited_by_count": cited_by,
        "citation_count_source": citation_source,
        "citation_count_opencitations": citations.citation_count if citations else None,
        "is_retracted": store.is_retracted if store else None,
        "retraction_crossref": retraction.crossref_is_retracted if retraction else None,
        "retraction_notice_doi": retraction.notice_doi if retraction else None,
        "pmcid": fulltext.pmcid if fulltext and fulltext.in_epmc else None,
        "type": store.work_type if store else None,
        "work_type": normalize_work_type(row.work_type) or None,
        "in_openalex": store is not None,
    }


async def _signals_by_doi(
    session: AsyncSession, dois: list[str]
) -> tuple[dict[str, WorkCitationCount], dict[str, WorkRetraction], dict[str, WorkFullText]]:
    """The per-DOI signal rows (citation counts, retraction checks,
    Europe PMC answers) for one page of works."""
    if not dois:
        return {}, {}, {}
    citations = {
        r.doi: r
        for r in (
            await session.execute(select(WorkCitationCount).where(WorkCitationCount.doi.in_(dois)))
        ).scalars()
    }
    retractions = {
        r.doi: r
        for r in (
            await session.execute(select(WorkRetraction).where(WorkRetraction.doi.in_(dois)))
        ).scalars()
    }
    fulltext = {
        r.doi: r
        for r in (
            await session.execute(select(WorkFullText).where(WorkFullText.doi.in_(dois)))
        ).scalars()
    }
    return citations, retractions, fulltext


async def _facts_by_uuid(
    session: AsyncSession, institution_id: int, pure_uuids: list[str]
) -> dict[str, OpenaireWorkFacts]:
    """OpenAIRE facts rows per work for one page of works."""
    if not pure_uuids:
        return {}
    rows = (
        await session.execute(
            select(OpenaireWorkFacts).where(
                OpenaireWorkFacts.institution_id == institution_id,
                OpenaireWorkFacts.pure_uuid.in_(pure_uuids),
            )
        )
    ).scalars()
    return {row.pure_uuid: row for row in rows}


async def _link_counts_by_uuid(
    session: AsyncSession, institution_id: int, pure_uuids: list[str]
) -> dict[str, int]:
    """OpenAIRE relation rows per work for one page of works (grouped
    count; the rows themselves stay unbuilt)."""
    if not pure_uuids:
        return {}
    rows = await session.execute(
        select(OpenaireWorkLink.pure_uuid, func.count())
        .where(
            OpenaireWorkLink.institution_id == institution_id,
            OpenaireWorkLink.pure_uuid.in_(pure_uuids),
        )
        .group_by(OpenaireWorkLink.pure_uuid)
    )
    return {uuid: int(n) for uuid, n in rows.all()}


def _enriched_block(row: OpenaireEnriched | None) -> dict[str, Any] | None:
    """Minimal `openaire` block from an enriched row: the works view reads
    the abstract and license; usage and identity stay unset."""
    if row is None or row.source_pk is None:
        return None
    return {
        "views": None,
        "downloads": None,
        "openaire_id": None,
        "oa_url": None,
        "license": row.license,
        "abstract": row.abstract,
        "oa_color": None,
        "diamond": False,
        "embargo_end": None,
        "fos": [],
        "projects": [],
        "links": 0,
    }


async def _enriched_by_doi(
    session: AsyncSession, dois: list[str | None]
) -> dict[str, OpenaireEnriched]:
    """openaire_enriched rows per DOI for one page of works (works whose
    identity never confirmed have no facts row to hang the block on).
    Item doi values are URL form; the rows key on the bare DOI, so the
    lookup runs on stripped values and callers read back through the
    same keys."""
    known = sorted({doi.removeprefix("https://doi.org/") for doi in dois if doi})
    if not known:
        return {}
    rows = (
        await session.execute(
            select(OpenaireEnriched).where(
                OpenaireEnriched.doi.in_(known),
                OpenaireEnriched.source_pk.is_not(None),
            )
        )
    ).scalars()
    by_doi = {row.doi: row for row in rows}
    # Key the answer the way callers ask: the item doi's URL form.
    return {
        doi: by_doi[doi.removeprefix("https://doi.org/")]
        for doi in dois
        if doi and doi.removeprefix("https://doi.org/") in by_doi
    }


def _openaire_block(facts: OpenaireWorkFacts | None, links: int = 0) -> dict[str, Any] | None:
    """The WorkItem `openaire` dict from a facts row; None when absent."""
    if facts is None:
        return None
    return {
        "views": facts.views,
        "downloads": facts.downloads,
        "openaire_id": facts.source_pk,
        "oa_url": facts.oa_url,
        "license": facts.license,
        "abstract": facts.abstract,
        "oa_color": facts.oa_color,
        "diamond": facts.diamond,
        "embargo_end": facts.embargo_end,
        "fos": facts.fos or [],
        "projects": facts.projects or [],
        "links": links,
    }


async def _page_authors(
    session: AsyncSession, institution_id: int, pure_uuids: list[str]
) -> dict[str, dict[str, list[dict[str, str]]]]:
    """Pure authors (roster order) per work for one page of works, with
    each author's research group where the roster knows one."""
    if not pure_uuids:
        return {}
    rows = (
        await session.execute(
            select(
                WorkPureAuthor.work_pure_uuid,
                Author.pure_uuid,
                Author.name,
                Author.research_group,
            )
            .join(
                Author,
                (Author.institution_id == WorkPureAuthor.institution_id)
                & (Author.pure_uuid == WorkPureAuthor.person_uuid),
            )
            .where(
                WorkPureAuthor.institution_id == institution_id,
                WorkPureAuthor.work_pure_uuid.in_(pure_uuids),
            )
            .order_by(WorkPureAuthor.work_pure_uuid, WorkPureAuthor.position, Author.name)
        )
    ).all()
    out: dict[str, dict[str, list[dict[str, str]]]] = {}
    for work_uuid, author_uuid, name, group in rows:
        entry = out.setdefault(work_uuid, {"ut_authors": [], "ut_groups": []})
        if author_uuid not in {a["id"] for a in entry["ut_authors"]}:
            entry["ut_authors"].append({"id": author_uuid, "name": name})
        if group and group not in {g["name"] for g in entry["ut_groups"]}:
            entry["ut_groups"].append({"name": group})
    return out


async def list_works(
    session: AsyncSession,
    issn_l: str,
    institution: Institution,
    page: int,
    page_size: int,
    year_range: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Paginated works over the stats population (see _venue_work_rows),
    store-enriched per DOI. Sorting stays in Python (bounded per journal):
    publication_year desc nulls last, cited_by_count desc, title asc.
    Page rows carry their Pure authors and research groups, plus the
    OpenAIRE facts block (openaire_work_facts row, None without a
    confirmed identity); pure_uuid rides along for the lookups and
    WorkItem drops it on render."""
    rows = await _venue_work_rows(session, issn_l, institution, year_range)
    store_by_doi = await _store_by_doi(
        session, institution.id, sorted({r.doi_normalized for r in rows if r.doi_normalized})
    )
    doi_set = sorted({r.doi_normalized for r in rows if r.doi_normalized})
    citations, retractions, fulltext = await _signals_by_doi(session, doi_set)
    items = []
    for row in rows:
        doi = row.doi_normalized
        item = _work_item(
            row,
            store_by_doi.get(doi),
            citations.get(doi),
            retractions.get(doi),
            fulltext.get(doi),
        )
        item["pure_uuid"] = row.pure_uuid
        items.append(item)
    items = ut_metadata.sort_work_items(items)
    page_items = items[(page - 1) * page_size : page * page_size]
    authors = await _page_authors(session, institution.id, [i["pure_uuid"] for i in page_items])
    facts = await _facts_by_uuid(session, institution.id, [i["pure_uuid"] for i in page_items])
    links = await _link_counts_by_uuid(
        session, institution.id, [i["pure_uuid"] for i in page_items]
    )
    enriched = await _enriched_by_doi(session, [i["doi"] for i in page_items])
    for item in page_items:
        entry = authors.get(item["pure_uuid"]) or {"ut_authors": [], "ut_groups": []}
        item["ut_authors"] = entry["ut_authors"]
        item["ut_groups"] = entry["ut_groups"]
        item["openaire"] = _openaire_block(
            facts.get(item["pure_uuid"]), links.get(item["pure_uuid"], 0)
        ) or _enriched_block(enriched.get(item["doi"]))
    return {
        "items": page_items,
        "total": len(items),
        "page": page,
        "page_size": page_size,
    }


async def institution_metrics(
    session: AsyncSession,
    issn_l: str,
    institution: Institution,
    year_range: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """Aggregates over the journal's works (both sides bounded to the
    institution's publication-year window): the fwci/retracted tiles ride
    the canonical side — the same stats population the works list and the
    search card serve — works-table rows, store-enriched per DOI for
    FWCI/retraction/OA status (decision 22). The venue-level OpenAlex
    numbers stay as separately named cross-check fields
    (openalex_matched, venue_fwci_*, cited_total; the store mixes harvest
    populations, so they are not UT-works numbers).

    An explicit publication-year range narrows the canonical side via the
    same year-scoped works join the works tab uses; the venue-level
    cross-check stays the data window (OpenAlex citations keep the
    registry convention)."""
    year_start = institution.data_window_start
    year_end = institution.data_window_end if institution.data_window_end is not None else 9999
    total, fwci_avg, fwci_n, retracted, cited_total = (
        await session.execute(
            select(
                func.count(),
                func.avg(OpenalexWork.fwci),
                func.count(OpenalexWork.fwci),
                func.count(case((OpenalexWork.is_retracted.is_(True), 1))),
                func.coalesce(func.sum(OpenalexWork.cited_by_count), 0),
            ).where(
                OpenalexWork.institution_id == institution.id,
                OpenalexWork.venue_issn_l == issn_l,
                OpenalexWork.year.between(year_start, year_end),
            )
        )
    ).one()
    metrics: dict[str, Any] = {
        # Venue-level OpenAlex store numbers: a labeled cross-check
        # (decision 22), not the tiles. The store mixes harvest
        # populations (author sweep + works_stats), so these describe the
        # venue's OpenAlex rows rather than the UT works.
        "openalex_matched": total,
        "venue_fwci_avg": float(fwci_avg) if fwci_avg is not None else None,
        "venue_fwci_n": fwci_n,
        "venue_retracted": retracted,
        "cited_total": cited_total,
        # The "UT works" tiles (decision 22): computed over the canonical
        # population below — the same works rows the works tab serves,
        # store-enriched per DOI. Filled in after the store lookup.
        "fwci_avg": None,
        "fwci_n": 0,
        "retracted": 0,
        "retracted_crossref": 0,
        "canonical_total": None,
        "canonical_retracted": None,
        "canonical_oa": None,
    }
    base = await _venue_work_rows(session, issn_l, institution, year_range)
    store_by_doi = await _store_by_doi(
        session, institution.id, sorted({r.doi_normalized for r in base if r.doi_normalized})
    )
    metrics["canonical_total"] = len(base)
    canonical_retracted = sum(
        1 for r in base if (s := store_by_doi.get(r.doi_normalized)) is not None and s.is_retracted
    )
    metrics["canonical_retracted"] = canonical_retracted
    metrics["retracted"] = canonical_retracted
    # Crossref-confirmed subset of the retracted tiles ("N retracted
    # works (Crossref-confirmed M)"): works whose store row is retracted
    # and whose work_retractions row agrees (agreement = confirmed).
    metric_dois = sorted({r.doi_normalized for r in base if r.doi_normalized})
    _, retractions, _ = await _signals_by_doi(session, metric_dois)
    metrics["retracted_crossref"] = sum(
        1
        for r in base
        if (s := store_by_doi.get(r.doi_normalized)) is not None
        and s.is_retracted
        and (sig := retractions.get(r.doi_normalized)) is not None
        and sig.agreement == "confirmed"
    )
    fwci_vals = [
        s.fwci
        for r in base
        if (s := store_by_doi.get(r.doi_normalized)) is not None and s.fwci is not None
    ]
    metrics["fwci_n"] = len(fwci_vals)
    metrics["fwci_avg"] = sum(fwci_vals) / len(fwci_vals) if fwci_vals else None
    metrics["canonical_oa"] = ut_metadata.oa_buckets(
        [
            {
                "oa_status": (s.oa_status if (s := store_by_doi.get(r.doi_normalized)) else None)
                or r.oa_status
            }
            for r in base
        ]
    )
    return metrics


async def openalex_info(session: AsyncSession, issn_l: str) -> dict[str, Any] | None:
    """Raw venue source object; None when no source row maps to the ISSN-L."""
    payload = await session.scalar(
        select(SourceRecord.payload)
        .where(
            SourceRecord.source == "openalex",
            SourceRecord.entity_type == "sources",
            SourceRecord.payload["issn_l"].astext == issn_l,
        )
        .order_by(SourceRecord.harvested_at.desc())
        .limit(1)
    )
    if payload is None:
        return None
    years = [entry["year"] for entry in payload.get("counts_by_year") or [] if entry.get("year")]
    topics = sorted(
        payload.get("topics") or [],
        key=lambda t: (t.get("count") is None, -(t.get("count") or 0)),
    )
    source_id = payload.get("id")
    return {
        "id": source_id,
        "url": f"{OPENALEX_URL}/{source_id}" if source_id else None,
        "cited_by_count": payload.get("cited_by_count"),
        "works_count": payload.get("works_count"),
        "host_organization_name": payload.get("host_organization_name"),
        "first_publication_year": min(years) if years else None,
        "last_publication_year": max(years) if years else None,
        "topics": topics,
    }


#: One-pass journal OpenAIRE card: counts over the facts store (page =
#: confirmed facts rows of this journal's non-retired works) plus the
#: work's most-open OpenAlex store row per DOI for the OA-color cross-check
#: (the CASE mirrors harvest.common.oa_openness_rank).
_OPENAIRE_INFO_SQL = text(
    """
    WITH page AS (
        SELECT oaf.pure_uuid, oaf.views, oaf.oa_url, oaf.diamond,
               oaf.oa_color, oaf.fos, oaf.projects, w.doi_normalized
        FROM openaire_work_facts oaf
        JOIN works w
          ON w.institution_id = oaf.institution_id
         AND w.pure_uuid = oaf.pure_uuid
        WHERE oaf.institution_id = :iid
          AND w.journal_issn_l = :issn_l
          AND w.retired_at IS NULL
          AND (:y0 IS NULL OR w.year BETWEEN :y0 AND :y1)
    ),
    store AS (
        SELECT DISTINCT ON (ow.doi_normalized) ow.doi_normalized, ow.oa_status
        FROM openalex_works ow
        WHERE ow.institution_id = :iid
          AND ow.doi_normalized IN (
              SELECT doi_normalized FROM page WHERE doi_normalized IS NOT NULL
          )
        ORDER BY ow.doi_normalized,
                 CASE ow.oa_status
                     WHEN 'diamond' THEN 5 WHEN 'gold' THEN 4 WHEN 'hybrid' THEN 3
                     WHEN 'bronze' THEN 2 WHEN 'green' THEN 1 ELSE 0
                 END DESC,
                 ow.w_id
    )
    SELECT
        (SELECT count(*) FROM page) AS matched_works,
        (SELECT count(*) FROM page WHERE oa_url IS NOT NULL) AS with_fulltext,
        (SELECT count(*) FROM page WHERE views IS NOT NULL) AS with_usage,
        (SELECT count(*) FROM page WHERE diamond) AS diamond_works,
        (
            SELECT count(*) FROM page p
            JOIN store s ON s.doi_normalized = p.doi_normalized
            WHERE p.oa_color IS NOT NULL AND s.oa_status IS NOT NULL
        ) AS oa_color_total,
        (
            SELECT count(*) FROM page p
            JOIN store s ON s.doi_normalized = p.doi_normalized
            WHERE p.oa_color IS NOT NULL AND s.oa_status IS NOT NULL
              AND lower(p.oa_color) <> lower(s.oa_status)
        ) AS oa_color_disagree,
        (
            SELECT coalesce(jsonb_agg(t), '[]'::jsonb) FROM (
                SELECT e.value AS subject, count(*) AS works
                FROM page p, jsonb_array_elements_text(p.fos) e
                GROUP BY e.value
                ORDER BY works DESC, e.value
                LIMIT 5
            ) t
        ) AS top_fos,
        (
            SELECT coalesce(jsonb_agg(t), '[]'::jsonb) FROM (
                SELECT pr->>'funder' AS funder, count(*) AS works
                FROM page p, jsonb_array_elements(p.projects) pr
                WHERE pr->>'funder' IS NOT NULL
                GROUP BY pr->>'funder'
                ORDER BY works DESC, funder
                LIMIT 5
            ) t
        ) AS top_funders
    """
).bindparams(
    # asyncpg needs the param types to bind NULL year bounds.
    bindparam("y0", type_=Integer),
    bindparam("y1", type_=Integer),
)


async def openaire_info(
    session: AsyncSession,
    institution: Institution,
    issn_l: str,
    year_range: tuple[int, int] | None = None,
) -> dict[str, Any]:
    """OpenAIRE cross-check for one journal, over the openaire_work_facts
    store (confirmed identities only, retired works dropped): match count,
    usage/fulltext/diamond tallies, the OA-color disagreement vs the work's
    most-open OpenAlex record, and the top subjects/funders. The counts
    narrow to the explicit publication-year range like the other detail
    sections."""
    row = (
        await session.execute(
            _OPENAIRE_INFO_SQL,
            {
                "iid": institution.id,
                "issn_l": issn_l,
                "y0": year_range[0] if year_range else None,
                "y1": year_range[1] if year_range else None,
            },
        )
    ).one()
    return {
        "matched_works": row.matched_works,
        "with_fulltext": row.with_fulltext,
        "with_usage": row.with_usage,
        "diamond_works": row.diamond_works,
        "oa_color_total": row.oa_color_total,
        "oa_color_disagree": row.oa_color_disagree,
        "top_fos": list(row.top_fos),
        "top_funders": list(row.top_funders),
    }


async def ai_policy_for_host(session: AsyncSession, host: str | None) -> AiPolicyOut | None:
    """The probed AI/TDM policy row of one host, as the API serves it;
    None when no probe row or no policy facts exist."""
    if not host:
        return None
    row = await session.scalar(select(AiPolicy).where(AiPolicy.host == host))
    if row is None or not any(
        (
            row.gptbot,
            row.ccbot,
            row.google_extended,
            row.claudebot,
            row.star,
            row.rsl_license_url,
            row.tdm_reservation,
            row.tdm_policy_url,
            row.ai_txt_summary,
            row.content_usage,
            row.ai_txt_present,
        )
    ):
        return None
    return AiPolicyOut(
        host=row.host,
        gptbot=row.gptbot,
        ccbot=row.ccbot,
        google_extended=row.google_extended,
        claudebot=row.claudebot,
        star=row.star,
        content_usage=row.content_usage or [],
        rsl_license_url=row.rsl_license_url,
        tdm_reservation=row.tdm_reservation,
        tdm_policy_url=row.tdm_policy_url,
        ai_txt_present=row.ai_txt_present,
        ai_txt_summary=row.ai_txt_summary,
        fetched_at=row.fetched_at,
        robots_txt_url=f"https://{row.host}/robots.txt",
        tdmrep_url=f"https://{row.host}/.well-known/tdmrep.json",
        ai_txt_url=f"https://{row.host}/ai.txt",
    )


async def ai_policy_for_journal(
    session: AsyncSession,
    journal: Any,
    platform_host: str | None,
) -> AiPolicyOut | None:
    """The journal's host policy, falling back to the publisher
    platform's. The DOAJ homepage decides the journal's host (the same
    precedence the served homepage uses); a journal on its own platform
    shows its own probe."""
    own_host = registrable_host(journal.doaj_homepage_url or journal.homepage_url)
    row = await ai_policy_for_host(session, own_host)
    if row is None and platform_host != own_host:
        row = await ai_policy_for_host(session, platform_host)
    return row
