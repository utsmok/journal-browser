"""/api/v1/journals: search + detail bundle with per-field attribution."""

import re
from typing import Annotated, Any, Literal, cast

from bibliofabric.export import ExportVenue, venue_to_bibtex, venue_to_ris
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BeforeValidator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, load_only

from ..config import get_settings
from ..db import get_session
from ..deps import InstitutionDep
from ..identifiers import normalize_fundref, normalize_issn_l, normalize_ror
from ..models import (
    ApcEvidence,
    Deal,
    DealInstitution,
    DealJournal,
    FunderComplianceAnswer,
    Institution,
    InstitutionWorksStats,
    IssnMap,
    JiscFunder,
    Journal,
    JournalApcAggregate,
    JournalArchive,
    JournalFlags,
    JournalIntegrity,
    Publisher,
    ScimagojrMetric,
)
from ..queries import cache_epoch
from ..schemas import (
    AiPolicyOut,
    ApcAggregateOut,
    ApcEvidenceOut,
    Attribution,
    ChannelLevelOut,
    ComplianceFallbackOut,
    ComplianceRouteKey,
    ComplianceRouteOut,
    ComplianceStatus,
    CrisGapsResponse,
    DealOut,
    FunderFitOut,
    GreenOaPolicy,
    GreenOaRoute,
    InstitutionMetrics,
    JournalBatchItem,
    JournalBatchResponse,
    JournalBibliodiversity,
    JournalComplianceResponse,
    JournalDetailResponse,
    JournalListItem,
    JournalSearchResponse,
    NeighbourhoodMap,
    OpenaireInfo,
    OpenalexInfo,
    OpenalexOnly,
    PartsRollup,
    Preservation,
    PreservationSource,
    RecommendRequest,
    RecommendResponse,
    ScimagojrOut,
    SimilarJournalItem,
    SimilarJournalsBundle,
    StatsYear,
    TrustCheckOut,
    UTAuthorship,
    VenueFieldProvenance,
    WorksPage,
)
from ..schemas import (
    JournalIntegrity as JournalIntegrityOut,
)
from ..services import (
    authorship,
    bibliodiversity,
    detail_enrichment,
    exports,
    neighbours,
    recommend,
    repo_links,
)
from ..services import compliance as compliance_service
from ..services import jct_calculate as jct_service
from ..services import search as search_service
from ..services.cache import SWR_CACHE, digest, swr_fetch, swr_put, swr_schedule
from ..services.concurrency import together
from ..services.deal_coverage import DEAL_FIELDS, deal_institution_join, dj_scope
from ..services.funder_fit import JournalFacts, compute_funder_fit
from ..services.works_query import (
    clamped_year_range,
    preferred_works_count,
    works_totals_by_source,
    yearly_works,
)
from ..vocab import GreenOa, OaType
from .params import JournalSort, PartsFilter, SearchIn

router = APIRouter(prefix="/journals", tags=["journals"])

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def _split_csv(v: str | list | None) -> list[str] | None:
    # FastAPI hands list-typed params the assembled list of query values;
    # the frontend sends one delimited key, repeated keys also work.
    if v is None:
        return None
    if isinstance(v, list):
        v = ",".join(v)
    parts = [s for s in re.split(r"[,|]", v) if s]
    return parts or None


def _split_pipe(v: str | None) -> list[str] | None:
    """Split pipe-delimited multi-select values; commas inside values stay intact."""
    if v is None:
        return None
    parts = [s for s in v.split("|") if s]
    return parts or None


#: Delimited multi-select enum filters, validated at the boundary (422).
OaTypeFilter = Annotated[list[OaType] | None, BeforeValidator(_split_csv), Query(max_length=60)]
GreenOaFilter = Annotated[list[GreenOa] | None, BeforeValidator(_split_csv), Query(max_length=80)]
FunderFitFilter = Annotated[
    list[Literal["compliant", "check", "no"]] | None,
    BeforeValidator(_split_csv),
    Query(max_length=60),
]


def _is_ignored(issn_l: str) -> bool:
    """Admin ignore-list: an ignored journal is treated as nonexistent."""
    return issn_l.upper() in set(get_settings().ignored_issns)


#: ISSN-Ls one batch lookup accepts; the shortlist page requests longer
#: saved lists in slices of this size.
BATCH_MAX = 100


def _batch_issn_ls(raw: str) -> list[str]:
    """Parse the issn_l query of the batch lookup into canonical ISSN-Ls,
    first occurrence order kept. 422 on a malformed value or on more than
    BATCH_MAX ISSN-Ls."""
    requested: list[str] = []
    for part in raw.split(","):
        issn_l = normalize_issn_l(part) if part.strip() else None
        if issn_l is None:
            raise HTTPException(status_code=422, detail=f"invalid ISSN-L: {part.strip()!r}")
        if issn_l not in requested:
            requested.append(issn_l)
    if len(requested) > BATCH_MAX:
        raise HTTPException(status_code=422, detail=f"at most {BATCH_MAX} ISSN-Ls per request")
    return requested


#: Record-page URL templates of the two registers (channel_levels harvest
#: stores the ids; the portals serve one page per channel).
JUFO_RECORD_URL = "https://jfp.csc.fi/jufoportal?Jufo_ID={id}"
HKDIR_RECORD_URL = "https://kanalregister.hkdir.no/tidsskrift?id={id}"


async def _funder_policy(session: AsyncSession, funder: str | None) -> dict | None:
    """Selected funder's verbatim publications_policy; 404 on an unknown
    funder, None when no funder is selected. Accepts the Jisc OPF funder id
    the existing URLs carry, a FundRef id ("100009795" or its 10.13039/…
    DOI), or a ROR id; fundref resolves through funder_ror_map into the
    canonical ROR key first (harvest/funder_ror_map.py)."""
    if funder is None:
        return None
    raw = funder.strip()
    if not raw:
        return None
    row = await session.get(JiscFunder, int(raw)) if raw.isdigit() else None
    if row is None and (fundref := normalize_fundref(raw)) is not None:
        row = (
            await session.execute(select(JiscFunder).where(JiscFunder.fundref == fundref))
        ).scalar_one_or_none()
    if row is None and (ror := normalize_ror(raw)) is not None:
        row = (
            await session.execute(select(JiscFunder).where(JiscFunder.ror == ror))
        ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail=f"funder {raw} not found")
    return row.publications_policy


#: Per-field source attribution (structural; caveat codes resolve against
#: the limitations registry served at /api/v1/meta/limitations).
ATTRIBUTION = {
    "title": Attribution(source="openalex", url="https://openalex.org"),
    "publisher": Attribution(source="openalex"),
    "metrics": Attribution(
        source="openalex",
        url="https://help.openalex.org/hc/en-us/articles/26611033839895",
        caveat_codes=["openalex-metrics"],
    ),
    "oa_status": Attribution(
        source="bibliocanon fusion (doaj canon + openalex)",
        url="https://doaj.org",
        caveat_codes=["doaj-canon", "openalex-oa-status", "openalex-coverage"],
    ),
    "stats": Attribution(
        source="pure (primary) + openalex (cross-check)",
        # per-institution research portal; substituted at response time
        url="",
        caveat_codes=["stats-window", "pure-canon-primary", "institution-affiliation"],
    ),
    "deals": Attribution(
        source="owner-curated register (openaccess.nl + JCT)",
        url="https://journalcheckertool.org/transformative-agreements/",
        caveat_codes=["jct-coverage", "openaccess-nl-prose", "issn-mapping"],
    ),
    "apc_evidence": Attribution(
        source="openalex + doaj (list) + openapc (paid)",
        url="https://github.com/OpenAPC/openapc-de",
        caveat_codes=["openapc-coverage", "openapc-fallback", "doaj-apc-declared"],
    ),
    "openalex": Attribution(source="openalex", url="https://openalex.org"),
    "openaire": Attribution(source="openaire", url="https://openaire.eu"),
    "works": Attribution(
        # per-institution label; substituted at response time
        source="",
        url="https://openalex.org",
    ),
    "scimagojr": Attribution(
        source="scimagojr",
        url="https://www.scimagojr.com",
        caveat_codes=["scimagojr-lag"],
    ),
    "green_oa": Attribution(
        source="Jisc Open Policy Finder",
        url="https://openpolicyfinder.jisc.ac.uk",
        caveat_codes=["jisc-policy-currency", "jisc-cc-by-nc-nd"],
    ),
    "license": Attribution(
        source="doaj",
        url="https://doaj.org",
        caveat_codes=["doaj-journal-fields"],
    ),
    "integrity": Attribution(
        source="openalex + crossref + doaj + retraction watch",
        url="https://retractionwatch.com/the-retraction-watch-hijacked-journal-checker",
    ),
    "preservation": Attribution(
        source="portico + doaj + crossref deposits",
        url="https://portico.org/coverage/titles",
        caveat_codes=["doaj-canon", "crossref-enrichment"],
    ),
    "ltwa": Attribution(
        source="ISSN LTWA",
        url="https://www.issn.org/2-resources/3-multi-sector/ltwa",
        caveat_codes=["ltwa-approximate"],
    ),
    "crossref": Attribution(
        source="crossref",
        url="https://www.crossref.org",
        caveat_codes=["crossref-journal-scope"],
    ),
    "channel_levels": Attribution(
        source="jufo (Finnish Publication Forum) + hkdir (Norwegian register)",
        url="https://kanalregister.hkdir.no",
    ),
}


def _to_list_item(data: dict) -> JournalListItem:
    # Service output is already converted; only raw rows (detail endpoint)
    # still carry the internal rank key to drop.
    data = dict(data)
    data.pop("rank", None)
    return JournalListItem(**data)


@router.get("", response_model=JournalSearchResponse)
async def search_journals(
    session: SessionDep,
    institution: InstitutionDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    search_in: SearchIn = "all",
    deal: Annotated[str, Query(pattern="^(any|covered|not_covered)$")] = "any",
    deal_id: Annotated[
        int | None, Query(ge=1, description="Filter to journals covered by a specific deal")
    ] = None,
    oa: bool | None = None,
    doaj: bool | None = None,
    topic: Annotated[str | None, Query(max_length=1000)] = None,
    publisher: Annotated[str | None, Query(max_length=1000)] = None,
    has_apc: bool | None = None,
    has_works: bool | None = None,
    oa_type: OaTypeFilter = None,
    green_oa: GreenOaFilter = None,
    pub_type: Annotated[str | None, Query(max_length=200)] = None,
    language: Annotated[
        str | None,
        Query(
            max_length=120,
            description="Comma-separated ISO 639-1 codes; unknown values match nothing",
        ),
    ] = None,
    license: Annotated[
        str | None,
        Query(
            max_length=200,
            description="Pipe-separated DOAJ license names (e.g. CC BY|CC BY-NC); "
            "OR-combined, unknown values match nothing",
        ),
    ] = None,
    scope_tag: Annotated[
        str | None,
        Query(
            max_length=300,
            description="Pipe-separated scope labels from the zero-shot tagger "
            "(e.g. medical journal|public health); OR-combined, unknown values match nothing",
        ),
    ] = None,
    preserved: Annotated[
        bool | None,
        Query(description="Only journals whose DOAJ record names a digital-preservation service"),
    ] = None,
    sort: JournalSort = "relevance",
    dir: Annotated[str | None, Query(pattern="^(asc|desc)$")] = None,
    cursor: Annotated[str | None, Query(max_length=512, pattern=r"^[A-Za-z0-9_-]*={0,2}$")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    include_facets: bool = True,
    funder: Annotated[
        str | None,
        Query(
            description="Jisc OPF funder id, FundRef id (10.13039/… or bare), or ROR id",
            max_length=64,
        ),
    ] = None,
    funder_fit: FunderFitFilter = None,
    year_from: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range start (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    year_to: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range end (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    active: Annotated[
        bool,
        Query(description="Only journals with works in the current or previous year"),
    ] = True,
    vouched: Annotated[
        bool,
        Query(
            description="Only journals on a curated list (Scimago, DOAJ, a deal, "
            "or a national/indexing list)"
        ),
    ] = True,
) -> JournalSearchResponse:
    # oa_type is a comma-separated multi-select, OR'd together server-side;
    # values validate against OaType at the boundary (422).
    funder_policy = await _funder_policy(session, funder)
    year_range = clamped_year_range(institution, year_from, year_to)
    result = await search_service.search_journals(
        session,
        institution_id=institution.id,
        q=q,
        search_in=search_in,
        deal=deal,
        deal_id=deal_id,
        oa=oa,
        doaj=doaj,
        topic=_split_pipe(topic),
        publisher=_split_pipe(publisher),
        has_apc=has_apc,
        has_works=has_works,
        oa_types=list(oa_type) if oa_type else None,
        green_oa=list(green_oa) if green_oa else None,
        pub_type=_split_pipe(pub_type),
        languages=_split_csv(language),
        license=_split_pipe(license),
        scope_tag=_split_pipe(scope_tag),
        preserved=preserved,
        sort=sort,
        dir=dir,
        cursor=cursor,
        limit=limit,
        include_facets=include_facets,
        funder_struct=funder_policy,
        funder_fit=list(funder_fit) if (funder_policy is not None and funder_fit) else None,
        year_from=year_range[0] if year_range else None,
        year_to=year_range[1] if year_range else None,
        active=active,
        vouched=vouched,
    )
    return JournalSearchResponse(
        items=[_to_list_item(item) for item in result["items"]],
        total=result["total"],
        next_cursor=result["next_cursor"],
        fuzzy=result["fuzzy"],
        facets=result["facets"],
    )


@router.get("/semantic-search", response_model=JournalSearchResponse)
async def semantic_search_journals(
    session: SessionDep,
    institution: InstitutionDep,
    q: Annotated[str, Query(min_length=2, max_length=512)],
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
    cursor: Annotated[str | None, Query(max_length=512, pattern=r"^[A-Za-z0-9_-]*={0,2}$")] = None,
    active: Annotated[
        bool,
        Query(description="Only journals with works in the current or previous year"),
    ] = True,
    vouched: Annotated[
        bool,
        Query(
            description="Only journals on a curated list (Scimago, DOAJ, a deal, "
            "or a national/indexing list)"
        ),
    ] = True,
) -> JournalSearchResponse:
    """Free-text "journals like this description" search over embeddings."""
    result = await search_service.semantic_search(
        session,
        q,
        institution.id,
        limit,
        cursor,
        active=active,
        vouched=vouched,
        inst_label=institution.short_name or institution.name,
    )
    return JournalSearchResponse(
        items=[_to_list_item(item) for item in result["items"]],
        total=result["total"],
        next_cursor=result["next_cursor"],
    )


@router.get("/batch", response_model=JournalBatchResponse)
async def journals_batch(
    session: SessionDep,
    institution: InstitutionDep,
    issn_l: Annotated[
        str,
        Query(
            max_length=1200,
            description="Comma-separated ISSN-Ls, hyphenated or bare; at most 100 values",
        ),
    ],
    year_from: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range start (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    year_to: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range end (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
) -> JournalBatchResponse:
    """Saved-journal lookup: list rows for an explicit ISSN-L set, in request
    order. ISSN-Ls outside the institution's browsable corpus come back in
    ``missing``."""
    requested = _batch_issn_ls(issn_l)
    year_range = clamped_year_range(institution, year_from, year_to)
    items = await search_service.journals_by_issn(
        session,
        institution_id=institution.id,
        issn_ls=requested,
        year_from=year_range[0] if year_range else None,
        year_to=year_range[1] if year_range else None,
    )
    served = {item["issn_l"] for item in items}
    return JournalBatchResponse(
        items=[JournalBatchItem(**item) for item in items],
        missing=[i for i in requested if i not in served],
    )


@router.get("/export")
async def export_shortlist(
    issn_l: str,
    format: Literal["ris", "bibtex"],
    session: SessionDep,
    institution: InstitutionDep,
) -> Response:
    """Saved-journal shortlist as RIS or BibTeX citation records, in request
    order. Every requested ISSN-L with a journal row exports, including rows
    below the browse corpus cutoff: the user saved them deliberately."""
    requested = _batch_issn_ls(issn_l)
    found = await session.scalars(
        select(Journal)
        .where(Journal.issn_l.in_(requested))
        .options(
            load_only(
                Journal.issn_l,
                Journal.title,
                Journal.issns,
                Journal.publisher_canonical,
                Journal.publisher_name,
                Journal.doaj_homepage_url,
                Journal.homepage_url,
            )
        )
    )
    by_issn = {journal.issn_l: journal for journal in found}
    venues = [
        ExportVenue(
            title=journal.title,
            issn_l=journal.issn_l,
            issns=tuple(journal.issns or ()),
            publisher=journal.publisher_canonical or journal.publisher_name,
            url=journal.doaj_homepage_url or journal.homepage_url,
        )
        for issn in requested
        if (journal := by_issn.get(issn)) is not None and journal.title
    ]
    if format == "ris":
        body, media_type, extension = (
            venue_to_ris(venues),
            "application/x-research-info-systems",
            "ris",
        )
    else:
        body, media_type, extension = venue_to_bibtex(venues), "application/x-bibtex", "bib"
    return Response(
        content=body,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="shortlist.{extension}"'},
    )


@router.post("/recommend", response_model=RecommendResponse)
async def recommend_journals(
    payload: RecommendRequest,
    session: SessionDep,
    institution: InstitutionDep,
) -> RecommendResponse:
    """Guided Journal Finder: local semantic retrieval + transparent OA/funder/budget ranking."""
    return await recommend.recommend_journals(session, institution, payload)


@router.get("/{issn_l}/similar", response_model=SimilarJournalsBundle)
async def similar_journals(
    issn_l: str, session: SessionDep, institution: InstitutionDep
) -> SimilarJournalsBundle:
    if _is_ignored(issn_l):
        raise HTTPException(status_code=404, detail="journal not found")
    similar = await search_service.similar_journals(
        session, issn_l, institution.id, inst_label=institution.short_name or institution.name
    )
    if similar is None:
        raise HTTPException(status_code=404, detail="journal not found")
    return SimilarJournalsBundle(
        **{key: [SimilarJournalItem(**item) for item in items] for key, items in similar.items()}
    )


@router.get("/{issn_l}/neighbours", response_model=NeighbourhoodMap)
async def journal_neighbours(
    issn_l: str, session: SessionDep, institution: InstitutionDep
) -> NeighbourhoodMap:
    """VOSviewer-style neighbourhood: the journal plus its nearest
    neighbours by embedding similarity and by co-citation in UT citing
    works, with a precomputed radial layout. 404 (the section stays hidden)
    when the journal has neither signal."""
    if _is_ignored(issn_l):
        raise HTTPException(status_code=404, detail="journal not found")
    payload = await neighbours.journal_neighbourhood(session, institution, issn_l)
    if payload is None:
        raise HTTPException(status_code=404, detail="no neighbourhood data")
    return NeighbourhoodMap.model_validate(payload)


@router.get("/{issn_l}/works", response_model=WorksPage)
async def journal_works(
    issn_l: str,
    session: SessionDep,
    institution: InstitutionDep,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
    year_from: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range start (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    year_to: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range end (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
) -> WorksPage:
    known = await session.scalar(select(Journal.issn_l).where(Journal.issn_l == issn_l.upper()))
    if known is None or _is_ignored(known):
        raise HTTPException(status_code=404, detail="journal not found")
    return WorksPage(
        **await detail_enrichment.list_works(
            session,
            known,
            institution,
            page,
            page_size,
            year_range=clamped_year_range(institution, year_from, year_to),
        )
    )


@router.get("/{issn_l}/openalex-only.csv")
async def journal_openalex_only_csv(
    issn_l: str,
    session: SessionDep,
    institution: InstitutionDep,
    year_from: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range start (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    year_to: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range end (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
) -> Response:
    """Uncapped CSV of the journal's CRIS-gap (OpenAlex-only) list."""
    return await exports.journal_openalex_only_csv(
        session,
        institution,
        issn_l,
        year_range=clamped_year_range(institution, year_from, year_to),
    )


@router.get("/{issn_l}/cris-gaps", response_model=CrisGapsResponse)
async def journal_cris_gaps(
    issn_l: str,
    session: SessionDep,
    institution: InstitutionDep,
    year_from: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range start (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    year_to: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range end (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    parts: PartsFilter = None,
) -> CrisGapsResponse:
    """Lazy-loaded CRIS-gap + book-chapter rollup for one journal."""
    issn_key = issn_l.upper()
    if _is_ignored(issn_key):
        raise HTTPException(status_code=404, detail="journal not found")
    known = await session.scalar(select(Journal.issn_l).where(Journal.issn_l == issn_key))
    if known is None:
        raise HTTPException(status_code=404, detail="journal not found")
    year_range = clamped_year_range(institution, year_from, year_to)
    parts_list = [str(p) for p in parts] if parts else None
    swr_key = ("journal_cris_gaps", institution.id, known, year_range, tuple(parts_list or ()))
    epoch = await cache_epoch(session)
    fresh, bundle = await swr_fetch(SWR_CACHE, swr_key, epoch)
    if fresh:
        return bundle
    if bundle is not None:
        swr_schedule(
            SWR_CACHE,
            swr_key,
            _journal_gaps_factory(institution.id, known, year_range, parts_list),
        )
        return bundle
    epoch, built = await _build_journal_gaps(session, institution, known, year_range, parts_list)
    swr_put(SWR_CACHE, swr_key, epoch, built)
    return built


def _journal_gaps_factory(
    iid: int, issn_l: str, year_range: tuple[int, int] | None, parts: list[str] | None
):
    async def _factory():
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from ..db import get_engine

        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            inst = (await session.scalars(select(Institution).where(Institution.id == iid))).one()
            return await _build_journal_gaps(session, inst, issn_l, year_range, parts)

    return _factory


async def _build_journal_gaps(
    session: AsyncSession,
    institution: Institution,
    issn_l: str,
    year_range: tuple[int, int] | None,
    parts: list[str] | None,
) -> tuple[Any, CrisGapsResponse]:
    async def _q_gaps(own: AsyncSession):
        return await authorship.venue_openalex_only(
            own, institution, issn_l=issn_l, year_range=year_range, parts=parts
        )

    async def _q_chapters(own: AsyncSession):
        return await authorship.chapter_rollup(
            own, institution, authorship.venue_gap_predicate(institution, [issn_l], year_range)
        )

    openalex_only, chapters = await together(session, [_q_gaps, _q_chapters])
    return await cache_epoch(session), CrisGapsResponse(
        openalex_only=OpenalexOnly(**openalex_only),
        chapter_rollup=PartsRollup(**chapters),
    )


@router.get("/{issn_l}/compliance", response_model=JournalComplianceResponse)
async def journal_compliance(
    issn_l: str,
    funder_id: Annotated[int, Query(description="Jisc OPF funder id")],
    session: SessionDep,
    institution: InstitutionDep,
) -> JournalComplianceResponse:
    """Additive 4-route JCT-mirror compliance verdict for one journal and funder.

    Reads the cached ``funder_compliance_answers`` row when present, falling
    back to the local engine live for funders outside the precomputed set.
    ``jct`` carries the Journal Checker Tool's own answer when it covers the
    funder: stored by the monthly prefill, or fetched live on a miss when no
    other fetch is running.
    """
    journal = await session.get(Journal, issn_l)
    if journal is None:
        raise HTTPException(status_code=404, detail=f"journal {issn_l} not found")
    funder = await session.get(JiscFunder, funder_id)
    if funder is None:
        raise HTTPException(status_code=404, detail=f"funder {funder_id} not found")
    jct = await jct_service.get_second_opinion(session, institution, issn_l, funder_id)
    cached = await session.get(FunderComplianceAnswer, (institution.id, issn_l, funder_id))
    if cached is not None:
        fallbacks_raw = (cached.fallbacks or {}).get("items") or []
        return JournalComplianceResponse(
            issn_l=issn_l,
            funder_id=funder_id,
            funder_name=funder.name,
            overall_status=cast(ComplianceStatus, cached.overall_status),
            primary_route=cast(ComplianceRouteKey | None, cached.primary_route),
            reason=cached.reason,
            routes=[ComplianceRouteOut.model_validate(r) for r in (cached.routes or [])],
            fallbacks=[ComplianceFallbackOut.model_validate(f) for f in fallbacks_raw],
            source="table",
            computed_at=cached.computed_at,
            jct=jct,
        )
    flags = await session.get(JournalFlags, (institution.id, issn_l))
    deal_facts = await compliance_service.load_journal_deals(session, institution.id, [issn_l])
    deals_for_journal = tuple(
        compliance_service.DealFact(
            id=d.id,
            esac_id=d.esac_id,
            publisher_name=d.publisher_name,
            status=d.status,
            corresponding_authors_only=d.corresponding_authors_only,
            cap_text=d.cap_text,
            cap_numbers=d.cap_numbers,
            summary=d.summary,
            conditions_text=d.conditions_text,
            cap_reached=bool(flags.deal_cap_reached) if flags is not None else False,
        )
        for d in deal_facts.get(issn_l, ())
    )
    oa_type_val = search_service.oa_type_value(
        journal.is_in_doaj,
        journal.is_oa,
        journal.latest_apc_euro is not None,
        search_service.has_positive_openalex_price(journal.apc_prices),
        bool(deals_for_journal) or bool(flags.deal_covered if flags is not None else False),
        journal.oa_status_observed,
        doaj_in_doaj=journal.doaj_in_doaj,
        doaj_has_apc=journal.doaj_has_apc,
        openaire_diamond=bool(flags.openaire_diamond) if flags is not None else False,
        fused_oa_model=journal.fused_oa_model,
        fused_has_apc=journal.fused_has_apc,
    )
    inp = compliance_service.ComplianceJournalInput(
        issn_l=journal.issn_l,
        oa_type=oa_type_val,
        doaj_in_doaj=journal.doaj_in_doaj,
        doaj_licenses=journal.doaj_licenses if isinstance(journal.doaj_licenses, list) else None,
        jisc_in_opf=journal.jisc_in_opf,
        jisc_oa_prohibited=journal.jisc_oa_prohibited,
        jisc_policy=journal.jisc_policy if isinstance(journal.jisc_policy, dict) else None,
        fully_oa=compliance_service.is_fully_oa(oa_type_val, journal.is_oa),
        deals=deals_for_journal,
    )
    verdict = compliance_service.evaluate_compliance(
        funder.id, funder.name, funder.publications_policy, inp
    )
    verdict.jct = jct
    return verdict


@router.get("/{issn_l}", response_model=JournalDetailResponse)
async def journal_detail(
    issn_l: str,
    session: SessionDep,
    institution: InstitutionDep,
    funder: Annotated[
        str | None,
        Query(
            description="Jisc OPF funder id, FundRef id (10.13039/… or bare), or ROR id",
            max_length=64,
        ),
    ] = None,
    year_from: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range start (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    year_to: Annotated[
        int | None,
        Query(
            ge=1900,
            le=2100,
            description="Publication-year range end (clamped to the "
            "institution's data window; default: the full window)",
        ),
    ] = None,
    include_gaps: bool = True,
) -> JournalDetailResponse:
    issn_key = issn_l.upper()
    if _is_ignored(issn_key):
        raise HTTPException(status_code=404, detail="journal not found")
    year_range = clamped_year_range(institution, year_from, year_to)
    settings = get_settings()
    swr_key = (
        "journal_detail",
        institution.id,
        issn_key,
        funder,
        year_range,
        include_gaps,
        digest(sorted(settings.ignored_issns)),
        institution.research_portal_url,
        institution.name,
    )
    epoch = await cache_epoch(session)
    fresh, bundle = await swr_fetch(SWR_CACHE, swr_key, epoch)
    if fresh:
        return bundle
    if bundle is not None:
        swr_schedule(
            SWR_CACHE,
            swr_key,
            _journal_detail_factory(institution.id, issn_key, funder, year_range, include_gaps),
        )
        return bundle
    epoch, built = await _build_journal_detail(
        session,
        institution,
        issn_key,
        funder=funder,
        year_range=year_range,
        include_gaps=include_gaps,
    )
    if built is None:
        raise HTTPException(status_code=404, detail="journal not found")
    swr_put(SWR_CACHE, swr_key, epoch, built)
    return built


def _journal_detail_factory(
    iid: int,
    issn_key: str,
    funder: str | None,
    year_range: tuple[int, int] | None,
    include_gaps: bool,
):
    async def _factory():
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from ..db import get_engine

        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            inst = (await session.scalars(select(Institution).where(Institution.id == iid))).one()
            return await _build_journal_detail(
                session,
                inst,
                issn_key,
                funder=funder,
                year_range=year_range,
                include_gaps=include_gaps,
            )

    return _factory


async def _ai_policy_for_journal(
    session: AsyncSession,
    journal: Journal,
    platform_host: str | None,
) -> AiPolicyOut | None:
    return await detail_enrichment.ai_policy_for_journal(session, journal, platform_host)


HIJACKED_CHECKER_URL = "https://retractionwatch.com/the-retraction-watch-hijacked-journal-checker"
PORTICO_HOLDINGS_URL = "https://portico.org/coverage/titles"


def _trust_checks(
    journal: Journal,
    integrity_row: JournalIntegrity | None,
    portal_issn: str | None,
    archive_rows: list[JournalArchive],
) -> list[TrustCheckOut]:
    """The journal's trust checklist (Think-Check-Submit style) from the
    columns OJB already stores: DOAJ membership, hijacked-list match,
    ISSN Portal registration, digital preservation. Every line names its
    source; a source that states nothing answers unknown, never a
    failure."""
    if journal.doaj_in_doaj is None:
        doaj_state = "unknown"
    else:
        doaj_state = "yes" if journal.doaj_in_doaj else "no"
    hijacked = integrity_row.hijacked if integrity_row is not None else None
    archives = sorted({row.archive for row in archive_rows})
    return [
        TrustCheckOut(
            check="doaj",
            state=doaj_state,
            source="DOAJ",
            url="https://doaj.org",
        ),
        TrustCheckOut(
            check="hijacked",
            state="unknown" if integrity_row is None else ("yes" if hijacked else "no"),
            detail=hijacked.get("title") if hijacked else None,
            source="Retraction Watch hijacked-journal list",
            url=HIJACKED_CHECKER_URL,
        ),
        TrustCheckOut(
            check="issn_portal",
            state="yes" if portal_issn else "unknown",
            detail=f"ISSN {portal_issn}" if portal_issn else None,
            source="ISSN Portal",
            url="https://portal.issn.org",
        ),
        TrustCheckOut(
            check="preservation",
            state="yes" if archives else "no",
            detail=", ".join(archives) or None,
            source="Portico + DOAJ + Crossref deposits",
            url=PORTICO_HOLDINGS_URL,
        ),
    ]


async def _build_journal_detail(
    session: AsyncSession,
    institution: Institution,
    issn_key: str,
    *,
    funder: str | None,
    year_range: tuple[int, int] | None,
    include_gaps: bool,
) -> tuple[Any, JournalDetailResponse | None]:
    journal = await session.scalar(
        select(Journal)
        .where(Journal.issn_l == issn_key)
        .options(
            defer(Journal.embedding),
            defer(Journal.search_vector),
            defer(Journal.search_text),
            defer(Journal.embedding_text_hash),
        )
    )
    if journal is None or _is_ignored(journal.issn_l):
        return await cache_epoch(session), None

    # Publisher registry links (Open Access NL deals profile), keyed by the
    # same canonical grouping the publisher directory uses. The whole row:
    # the bibliodiversity block also reads the ROR country and types, and
    # the AI-policy block falls back to the probe's derived platform host.
    canonical_pub = journal.publisher_canonical or journal.publisher_name
    publisher_row = (
        (await session.scalar(select(Publisher).where(Publisher.name == canonical_pub)))
        if canonical_pub
        else None
    )
    oa_nl_slug = publisher_row.openaccess_nl_slug if publisher_row else None
    ai_policy = await _ai_policy_for_journal(
        session, journal, publisher_row.platform_host if publisher_row else None
    )

    # Effective coverage: a shared deal_journals row applies unless the
    # institution's relation opts into a scoped override list.
    deal_rows = (
        await session.execute(
            select(Deal, Publisher.name)
            .select_from(Deal)
            # Relation first: the DealJournal ON clause reads
            # journal_override from it.
            .join(DealInstitution, deal_institution_join(institution.id))
            .join(
                DealJournal,
                (DealJournal.deal_id == Deal.id)
                & dj_scope(institution.id)
                & DealJournal.excluded.is_not(True)
                & (DealJournal.issn_l == journal.issn_l),
            )
            .outerjoin(Publisher, Publisher.id == Deal.publisher_id)
            .where(Deal.status == "current")
        )
    ).all()
    deals = [d for d, _name in deal_rows]
    publisher_names = {d.id: name for d, name in deal_rows}
    # Reads the denormalized flags (harvest.denorm) shared with the search list.
    flags_row = (
        await session.execute(
            select(JournalFlags.deal_cap_reached, JournalFlags.openaire_diamond).where(
                JournalFlags.institution_id == institution.id,
                JournalFlags.issn_l == journal.issn_l,
            )
        )
    ).one_or_none()
    deal_cap_reached = bool(flags_row.deal_cap_reached) if flags_row else False
    openaire_diamond = bool(flags_row.openaire_diamond) if flags_row else False
    # One row per year: the institution's own works (pure_canon) when they
    # have a row, else the OpenAlex institution-filter row; count and OA
    # split always from that same row (see works_query.yearly_works). The
    # OpenAlex rows stay visible through stats_totals as the labeled
    # cross-check (decision 13-style honesty about sources).
    stats_rows = list(
        (
            await session.execute(
                select(InstitutionWorksStats)
                .where(
                    InstitutionWorksStats.issn_l == journal.issn_l,
                    InstitutionWorksStats.institution_id == institution.id,
                    # Institution data window (denorm.py convention).
                    InstitutionWorksStats.year >= institution.data_window_start,
                    InstitutionWorksStats.year
                    <= (
                        institution.data_window_end
                        if institution.data_window_end is not None
                        else 9999
                    ),
                )
                .order_by(InstitutionWorksStats.year)
            )
        )
        .scalars()
        .all()
    )
    stats_totals = works_totals_by_source(stats_rows)
    stats = yearly_works(stats_rows)
    sjr_rows = list(
        (
            await session.execute(
                select(ScimagojrMetric)
                .where(ScimagojrMetric.issn_l == journal.issn_l)
                .order_by(ScimagojrMetric.year)
            )
        )
        .scalars()
        .all()
    )
    # Archive holdings (Portico / DOAJ / Crossref deposits, rebuilt by
    # jobs/harvest_preservation.py). Empty list = no source names one.
    archive_rows = list(
        (
            await session.execute(
                select(JournalArchive)
                .where(JournalArchive.issn_l == journal.issn_l)
                .order_by(JournalArchive.archive, JournalArchive.source)
            )
        )
        .scalars()
        .all()
    )
    aggregates = list(
        (
            await session.execute(
                select(JournalApcAggregate)
                .where(JournalApcAggregate.issn_l == journal.issn_l)
                .order_by(JournalApcAggregate.period.desc())
                .limit(10)
            )
        )
        .scalars()
        .all()
    )
    paid_aggregates = list(
        (
            await session.execute(
                select(JournalApcAggregate)
                .where(
                    JournalApcAggregate.issn_l == journal.issn_l,
                    JournalApcAggregate.euro_max.is_not(None),
                    JournalApcAggregate.euro_max > 0,
                )
                .order_by(JournalApcAggregate.period.desc())
            )
        )
        .scalars()
        .all()
    )
    evidence = list(
        (
            await session.execute(
                select(ApcEvidence)
                .where(ApcEvidence.issn_l == journal.issn_l)
                .order_by(ApcEvidence.period.desc())
                .limit(25)
            )
        )
        .scalars()
        .all()
    )

    summary_stats = journal.summary_stats or {}
    policy = journal.jisc_policy
    routes = {
        version: GreenOaRoute(**route)
        for version, route in ((policy.get("routes") or {}) if policy else {}).items()
    }
    # Sorted, because the order of a set changes from one process to the
    # next and becomes the key order of this response.
    green_names = sorted(
        {name for route in routes.values() for name in route.repositories}, key=str.lower
    )
    green_oa = (
        GreenOaPolicy(
            in_opf=journal.jisc_in_opf is True,
            oa_prohibited=policy.get("open_access_prohibited"),
            routes=routes,
            internal_moniker=policy.get("internal_moniker"),
            urls=policy.get("urls") or [],
            repository_links=await repo_links.repository_links(session, green_names),
            repository_facts=await repo_links.repository_facts(session, green_names),
            policy_uri=policy.get("policy_uri"),
            harvested_at=journal.jisc_harvested_at,
        )
        if policy is not None
        else None
    )
    oa_type_val = search_service.oa_type_value(
        journal.is_in_doaj,
        journal.is_oa,
        any((a.paid_count or 0) > 0 for a in aggregates) or journal.latest_apc_euro is not None,
        search_service.has_positive_openalex_price(journal.apc_prices),
        bool(deals),
        journal.oa_status_observed,
        doaj_in_doaj=journal.doaj_in_doaj,
        doaj_has_apc=journal.doaj_has_apc,
        openaire_diamond=openaire_diamond,
        fused_oa_model=journal.fused_oa_model,
        fused_has_apc=journal.fused_has_apc,
    )
    funder_policy = await _funder_policy(session, funder)
    funder_fit = None
    if funder_policy is not None:
        deal_facts = [
            compliance_service.DealFact(
                id=d.id,
                esac_id=d.esac_id,
                publisher_name=publisher_names.get(d.id),
                status=d.status,
                corresponding_authors_only=d.corresponding_authors_only,
                cap_text=d.cap_text,
                cap_numbers=d.cap_numbers,
                summary=d.summary,
                conditions_text=d.conditions_text,
            )
            for d in deals
        ]
        fully_oa = compliance_service.is_fully_oa(oa_type_val, journal.is_oa)
        active_non_discount = [
            df
            for df in deal_facts
            if df.status == "current"
            and not compliance_service.is_discount_only_deal(df, fully_oa=fully_oa)
        ]
        accepted_route = routes.get("accepted")
        published_route = routes.get("published")
        fit = compute_funder_fit(
            funder_policy,
            JournalFacts(
                oa_type=oa_type_val,
                prohibited=journal.jisc_oa_prohibited,
                sa_submitted=journal.jisc_allows_sa_submitted,
                sa_accepted=journal.jisc_allows_sa_accepted,
                sa_published=journal.jisc_allows_sa_published,
                deal_covered=bool(deals),
                publisher_name=journal.publisher_name,
                embargo_accepted_months=journal.jisc_embargo_accepted_months,
                embargo_published_months=(
                    published_route.embargo_months if published_route is not None else None
                ),
                accepted_licenses=(
                    list(accepted_route.licenses) if accepted_route is not None else None
                ),
                published_licenses=(
                    list(published_route.licenses) if published_route is not None else None
                ),
                deal_ca_only=(
                    all(df.corresponding_authors_only is True for df in active_non_discount)
                    if active_non_discount
                    else None
                ),
                deal_capped=(
                    all(compliance_service.is_capped_deal(df) for df in active_non_discount)
                    if active_non_discount
                    else False
                ),
                deal_discount_only=bool(deal_facts) and not active_non_discount,
            ),
        )
        funder_fit = FunderFitOut(status=fit.status, reasons=fit.reasons)

    async def _q_oa_info(own: AsyncSession):
        return await detail_enrichment.openalex_info(own, journal.issn_l)

    async def _q_openaire(own: AsyncSession):
        return await detail_enrichment.openaire_info(own, institution, journal.issn_l, year_range)

    async def _q_inst_metrics(own: AsyncSession):
        return await detail_enrichment.institution_metrics(
            own, journal.issn_l, institution, year_range
        )

    async def _q_ut_authorship(own: AsyncSession):
        return await authorship.venue_authorship(
            own, institution, issn_l=journal.issn_l, year_range=year_range
        )

    async def _q_gaps(own: AsyncSession):
        if include_gaps:
            return await authorship.venue_openalex_only(
                own, institution, issn_l=journal.issn_l, year_range=year_range
            )
        return await authorship.venue_openalex_only_counts(
            own, institution, issn_l=journal.issn_l, year_range=year_range
        )

    async def _q_integrity(own: AsyncSession):
        return await own.scalar(
            select(JournalIntegrity).where(JournalIntegrity.issn_l == journal.issn_l)
        )

    async def _q_portal_issn(own: AsyncSession):
        # The ISSN Portal passes (harvest/issn_portal.py) stamp
        # source='issn_portal' rows; one under any of the journal's ISSNs
        # proves Portal registration.
        return await own.scalar(
            select(IssnMap.issn)
            .where(
                IssnMap.issn.in_({journal.issn_l, *(journal.issns or [])}),
                IssnMap.source == "issn_portal",
            )
            .limit(1)
        )

    (
        openalex_info,
        openaire_dict,
        inst_metrics_dict,
        ut_auth_dict,
        gaps_dict,
        integrity_row,
        portal_issn,
    ) = await together(
        session,
        [
            _q_oa_info,
            _q_openaire,
            _q_inst_metrics,
            _q_ut_authorship,
            _q_gaps,
            _q_integrity,
            _q_portal_issn,
        ],
    )

    integrity = None
    if integrity_row is not None:
        integrity = JournalIntegrityOut.model_validate(integrity_row, from_attributes=True)

    # Same APC fields as a search row: the shown price from the journal's
    # denormalized columns, the paid block from the aggregates above.
    apc = search_service.shown_price(
        {
            "list_price_source": journal.list_price_source,
            "list_price_currency": journal.list_price_currency,
            "list_price_amount": journal.list_price_amount,
            "list_price_year": journal.list_price_year,
            "list_price_euro": journal.list_price_euro,
            "latest_apc_euro": journal.latest_apc_euro,
            "latest_apc_period": journal.latest_apc_period,
        }
    )
    apc.update(search_service.paid_block(paid_aggregates))
    # National register publication levels (harvest/channel_levels.py);
    # the record-page link rides on the register id the harvest stored.
    channel_levels = []
    if journal.jufo_level is not None:
        channel_levels.append(
            ChannelLevelOut(
                registry="jufo",
                level=str(journal.jufo_level),
                year=journal.jufo_level_year,
                url=JUFO_RECORD_URL.format(id=journal.jufo_id) if journal.jufo_id else None,
            )
        )
    if journal.hkdir_level:
        channel_levels.append(
            ChannelLevelOut(
                registry="hkdir",
                level=journal.hkdir_level,
                year=journal.hkdir_level_year,
                url=HKDIR_RECORD_URL.format(id=journal.hkdir_id) if journal.hkdir_id else None,
            )
        )
    return await cache_epoch(session), JournalDetailResponse(
        journal=JournalListItem(
            issn_l=journal.issn_l,
            title=journal.title,
            publisher_name=journal.publisher_name,
            publisher_canonical=journal.publisher_canonical,
            is_oa=journal.is_oa,
            is_in_doaj=journal.is_in_doaj,
            in_scimago=journal.in_scimago,
            last_active_year=journal.last_active_year,
            deal_covered=bool(deals),
            deal_cap_reached=deal_cap_reached,
            works=preferred_works_count(stats_rows),
            oa_type=oa_type_val,
            **apc,
        ),
        stats_totals=stats_totals,
        issns=journal.issns or [],
        alternate_titles=journal.alternate_titles or [],
        topics=journal.topics or [],
        apc_prices=journal.apc_prices or [],
        summary_stats=summary_stats or None,
        counts_by_year=journal.counts_by_year or [],
        homepage_url=journal.doaj_homepage_url or journal.homepage_url,
        doaj_homepage_url=journal.doaj_homepage_url,
        homepage_url_source=("doaj" if journal.doaj_homepage_url else journal.homepage_url_source),
        language_source=journal.language_source,
        doaj_licenses=journal.doaj_licenses or [],
        doaj_persistence=journal.doaj_persistence or [],
        doaj_languages=journal.doaj_languages or [],
        doaj_subjects=journal.doaj_subjects or [],
        doaj_oa_start=journal.doaj_oa_start,
        doaj_boai=journal.doaj_boai,
        doaj_review_process=journal.doaj_review_process,
        doaj_principles=journal.doaj_principles,
        short_title=journal.short_title,
        crossref_dois_by_year=journal.crossref_dois_by_year or {},
        crossref_coverage=journal.crossref_coverage or {},
        crossref_harvested_at=journal.crossref_harvested_at,
        preservation=Preservation(
            archives=[
                PreservationSource(
                    archive=row.archive,
                    source=row.source,
                    status=row.status,
                    years=row.years_text,
                    first_year=row.first_year,
                    last_year=row.last_year,
                    url=row.source_url,
                )
                for row in archive_rows
            ],
            no_known_archive=not archive_rows,
        ),
        openaccess_nl_slug=oa_nl_slug,
        type=journal.type,
        harvested_at=journal.harvested_at,
        deals=[
            DealOut(
                **{c: getattr(d, c) for c in DEAL_FIELDS if hasattr(d, c)},
                publisher_name=publisher_names.get(d.id),
            )
            for d in deals
        ],
        stats=[StatsYear(**s) for s in stats],
        scimagojr=[
            ScimagojrOut(
                year=r.year,
                sjr=r.sjr,
                best_quartile=None if r.best_quartile == "-" else r.best_quartile,
                h_index=r.h_index,
            )
            for r in sjr_rows
        ],
        apc_aggregates=[
            ApcAggregateOut(
                period=a.period,
                article_count=a.article_count,
                paid_count=a.paid_count,
                zero_count=a.zero_count,
                euro_min=a.euro_min,
                euro_max=a.euro_max,
                euro_mean=a.euro_mean,
            )
            for a in aggregates
        ],
        apc_evidence=[ApcEvidenceOut.model_validate(e) for e in evidence],
        venue_provenance=[
            VenueFieldProvenance.model_validate(entry) for entry in journal.fused_provenance or []
        ],
        channel_levels=channel_levels,
        trust_checks=_trust_checks(journal, integrity_row, portal_issn, archive_rows),
        openalex=OpenalexInfo(**openalex_info) if openalex_info else None,
        openaire=OpenaireInfo(**openaire_dict),
        ai_policy=ai_policy,
        green_oa=green_oa,
        funder_fit=funder_fit,
        institution_metrics=InstitutionMetrics(**inst_metrics_dict),
        bibliodiversity=JournalBibliodiversity(
            **bibliodiversity.journal_indicators(
                journal,
                publisher_row,
                oa_type_val,
                (await bibliodiversity.jisc_publisher_types(session, [journal.issn_l])).get(
                    journal.issn_l
                ),
            )
        ),
        ut_authorship=UTAuthorship(**ut_auth_dict),
        openalex_only=OpenalexOnly(**gaps_dict),
        integrity=integrity,
        attribution={
            **ATTRIBUTION,
            "stats": ATTRIBUTION["stats"].model_copy(
                update={"url": institution.research_portal_url}
            ),
            "works": ATTRIBUTION["works"].model_copy(
                update={"source": f"openalex works of {institution.name} publications"}
            ),
        },
    )
