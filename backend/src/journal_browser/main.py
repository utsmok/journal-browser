import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager, suppress
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__
from .config import get_settings
from .db import get_engine, get_session
from .logging_setup import REQUEST_ID_HEADER, configure_logging, new_request_id, request_id_ctx
from .ratelimit import RateLimitMiddleware
from .routers import (
    admin,
    api_docs,
    authors,
    citations,
    cited,
    collaborations,
    deals,
    docs,
    feedback,
    funders,
    institutions,
    journals,
    meta,
    orgunits,
    publishers,
    usage,
)
from .services.cache import (
    disable_store,
    enable_store,
    mark_revalidating,
    revalidating,
    schedule_revalidation,
    stale_served,
    start_request,
    truncate_store,
)
from .services.export_cache import clear_exports
from .services.search import semantic_index

logger = logging.getLogger(__name__)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(institutions.router)
# Admin before the scoped router: /admin/deals must not be captured by
# /{institution_code}/deals.
api_router.include_router(admin.router)
# Feedback intake before the scoped router, same reason as /admin.
api_router.include_router(feedback.router)
# Docs before the scoped router, same reason as /admin: /api/v1/docs must
# not be captured by /{institution_code}.
api_router.include_router(docs.router)
# Usage intake before the scoped router, same reason as /admin.
api_router.include_router(usage.router)
# Public API reference before the scoped router, same reason as /admin.
api_router.include_router(api_docs.router)
# Institution-scoped surface: /api/v1/{code}/journals|deals|meta/...
scoped_router = APIRouter(prefix="/{institution_code}")
scoped_router.include_router(journals.router)
scoped_router.include_router(funders.router)
scoped_router.include_router(authors.router)
scoped_router.include_router(citations.router)
scoped_router.include_router(publishers.router)
scoped_router.include_router(orgunits.router)
scoped_router.include_router(collaborations.router)
scoped_router.include_router(cited.router)
scoped_router.include_router(deals.router)
scoped_router.include_router(meta.router)
api_router.include_router(scoped_router)


@api_router.get("/healthz")
async def healthz(session: AsyncSession = Depends(get_session)) -> dict:
    await session.execute(text("SELECT 1"))
    return {"status": "ok", "version": __version__}


class RequestObservabilityMiddleware:
    """ASGI middleware: adopt an inbound X-Request-ID (or mint one), echo
    it on the response, and write one line per request with method, path,
    status, and duration. configure_logging() puts the id on every log
    line emitted while the request runs, so server errors and harvest
    logs become greppable to the same id."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = _inbound_request_id(scope) or new_request_id()
        token = request_id_ctx.set(rid)
        started = time.perf_counter()
        status: int | None = None

        async def send_with_request_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message).append(REQUEST_ID_HEADER, rid)
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            elapsed_ms = round((time.perf_counter() - started) * 1000)
            request_id_ctx.reset(token)
            logger.info(
                "%s %s -> %s (%s ms)",
                scope.get("method", "-"),
                scope.get("path", "-"),
                status if status is not None else "no-response",
                elapsed_ms,
            )


def _inbound_request_id(scope: Scope) -> str | None:
    for key, value in scope.get("headers") or []:
        if key == REQUEST_ID_HEADER.encode():
            candidate = value.decode("latin-1").strip()
            if candidate and len(candidate) <= 128:
                return candidate
    return None


class SecurityHeadersMiddleware:
    """Security headers on every API response, 429s and CORS rejections
    included. next.config.mjs sets them on the pages Next.js serves; /api/*
    is proxied to this app, so it sets its own. HSTS stays out: the edge
    sets it."""

    HEADERS = (
        ("x-content-type-options", "nosniff"),
        ("x-frame-options", "DENY"),
        ("referrer-policy", "strict-origin-when-cross-origin"),
        ("permissions-policy", "camera=(), microphone=(), geolocation=()"),
    )

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for key, value in self.HEADERS:
                    headers.setdefault(key, value)
            await send(message)

        await self.app(scope, receive, send_with_security_headers)


class RevalidateStaleResponses:
    """ASGI middleware for the cache store (services/cache.py, "rows of
    another build"). A GET answered from entries that the previous
    deployment built is re-run in the background with those entries
    bypassed, so the new code rebuilds them where nobody waits for it.
    The re-run goes through the inner app only: no access log line, no
    rate-limit charge, and it never schedules a re-run of its own."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if (
            scope["type"] != "http"
            or scope.get("method") != "GET"
            or path.startswith("/api/v1/admin")
            or revalidating()
        ):
            await self.app(scope, receive, send)
            return
        start_request()
        status: int | None = None

        async def send_noting_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        await self.app(scope, receive, send_noting_status)
        if status is not None and status < 400 and stale_served():
            qs = tuple(sorted(parse_qsl(scope.get("query_string", b"").decode("latin-1"))))
            key = (path, qs)
            schedule_revalidation(key, lambda: self._rerun(scope))

    async def _rerun(self, scope: Scope) -> None:
        """The request again with nobody listening: it exists for the
        cache_put() calls its handlers make."""
        blocked = asyncio.Event()

        async def receive_nothing() -> Message:
            # A streaming response waits for a disconnect while it sends.
            # None ever comes, so it sends everything.
            await blocked.wait()
            return {"type": "http.disconnect"}

        async def send_nowhere(_message: Message) -> None:
            return None

        headers = [
            (k, v)
            for k, v in (scope.get("headers") or [])
            if k.lower() not in (b"authorization", b"cookie")
        ]
        again = {**scope, "headers": headers, "state": dict(scope.get("state") or {})}
        await self.app(again, receive_nothing, send_nowhere)


def _warm_embedding_model() -> None:
    """Load the ~130 MB ONNX query encoder off the request path, so the
    first semantic search after a restart does not pay the model load.
    JB_SKIP_EMBEDDING_WARMUP=1 skips the load (offline schema dumps, CI)."""
    if os.environ.get("JB_SKIP_EMBEDDING_WARMUP") == "1":
        return
    import threading

    from .services.embeddings import encode_query

    threading.Thread(target=lambda: encode_query("warmup"), daemon=True).start()


USAGE_PRUNE_FIRST_DELAY_S = 60
USAGE_PRUNE_INTERVAL_S = 24 * 60 * 60
VECTOR_WARM_DELAY_S = 5
SNAPSHOT_WARM_DELAY_S = 2
SNAPSHOT_REFRESH_INTERVAL_S = 6 * 3600


async def _warm_snapshots_task() -> None:
    """Build list snapshots, default browse facets, and fast detail bundles
    for every institution with authors after boot and every six hours."""
    # Boot warmers skip wholesale in CI and offline dumps.
    if os.environ.get("JB_SKIP_EMBEDDING_WARMUP") == "1":
        return
    # Entries the previous deployment built are served to visitors and
    # rebuilt in the background; the warmer builds them itself instead.
    mark_revalidating()
    await asyncio.sleep(SNAPSHOT_WARM_DELAY_S)
    while True:
        try:
            from datetime import UTC, datetime

            from .models import Author, Institution
            from .services import authors, collaborations, deals, funders, orgunits, publishers
            from .services.read_deals import read_deals_list
            from .services.search import search_journals, semantic_index
            from .services.works_query import clamped_year_range

            maker = async_sessionmaker(get_engine(), expire_on_commit=False)
            async with maker() as session:
                subq = select(Author.institution_id).distinct()
                rows = await session.scalars(select(Institution).where(Institution.id.in_(subq)))
                insts = rows.all()
            cur_year = datetime.now(UTC).year
            for inst in insts:
                async with maker() as session:
                    fac_res = await orgunits.search_orgunits(
                        session, institution=inst, level="faculty"
                    )
                    pub_res = await publishers.search_publishers(session, institution_id=inst.id)
                    await authors.search_authors(
                        session,
                        inst.id,
                        None,
                        limit=authors.DEFAULT_LIMIT,
                        require_confirmed=inst.require_confirmed_affiliation,
                    )
                    await search_journals(session, institution_id=inst.id, limit=1)

                # Warm deals, funders, collaborations, and Last-5-Years presets.
                try:
                    async with maker() as session:
                        await deals.deals_list(session, inst, "current")
                except Exception:
                    logger.exception("warm deals failed for %s", inst.code)

                try:
                    async with maker() as session:
                        await read_deals_list(session, inst)
                except Exception:
                    logger.exception("warm read deals failed for %s", inst.code)

                try:
                    async with maker() as session:
                        canon = await funders.canon_links(session)
                        await funders.ut_work_counts(session, inst)
                        await funders.ut_funder_work_counts(session, inst, canon.bare_ids)
                except Exception:
                    logger.exception("warm funders failed for %s", inst.code)

                try:
                    async with maker() as session:
                        await collaborations.search_collaborations(
                            session,
                            inst,
                            collaborations.CollaborationFilters(),
                            sort="works",
                            direction="desc",
                            offset=0,
                            limit=25,
                            include_facets=True,
                        )
                        await collaborations.collaboration_map(
                            session, inst, collaborations.CollaborationFilters()
                        )
                except Exception:
                    logger.exception("warm collaborations failed for %s", inst.code)

                last5_end = min(inst.data_window_end or cur_year, cur_year)
                last5_start = max(inst.data_window_start, last5_end - 4)
                last5 = clamped_year_range(inst, last5_start, last5_end)
                if last5 is not None:
                    try:
                        async with maker() as session:
                            await publishers.search_publishers(
                                session, institution_id=inst.id, years=last5, include_facets=False
                            )
                            await orgunits.search_orgunits(
                                session, institution=inst, level="faculty", year_range=last5
                            )
                            await search_journals(
                                session,
                                institution_id=inst.id,
                                limit=1,
                                year_from=last5[0],
                                year_to=last5[1],
                            )
                    except Exception:
                        logger.exception("warm last5 failed for %s", inst.code)

                # Warm the cited-references dashboard defaults (same filter
                # defaults as the /cited routes) and the default-range
                # references workbook, so first visits and downloads are
                # served from cache.
                try:
                    import importlib
                    from datetime import date

                    from .config import get_settings
                    from .services.cited.filters import CitedFilters

                    cited_citing = importlib.import_module("journal_browser.services.cited.citing")
                    cited_references = importlib.import_module(
                        "journal_browser.services.cited.references"
                    )
                    year_range = (get_settings().cited_works_from_year, date.today().year)
                    cited_filters = CitedFilters(year_range=year_range)
                    async with maker() as session:
                        await cited_citing.coverage_rows(session, inst, cited_filters)
                        await cited_citing.citing(
                            session,
                            inst,
                            cited_filters,
                            sort="year",
                            direction="desc",
                            offset=0,
                            limit=50,
                        )
                        await cited_citing.citing_journals(session, inst, cited_filters)
                    async with maker() as session:
                        await cited_references.references_xlsx(session, inst, cited_filters)
                    async with maker() as session:
                        cited_cocitation = importlib.import_module(
                            "journal_browser.services.cited.cocitation"
                        )
                        await cited_cocitation.cocitation_sources(session, inst, cited_filters)
                    # The journals tab's default view (references desc,
                    # first page): lean bundle plus the enriched page.
                    async with maker() as session:
                        cited_journals = importlib.import_module(
                            "journal_browser.services.cited.journals"
                        )
                        await cited_journals.journals(
                            session,
                            inst,
                            cited_filters,
                            sort="references",
                            direction="desc",
                            offset=0,
                            limit=50,
                            unit="references",
                        )
                except Exception:
                    logger.exception("warm cited references failed for %s", inst.code)

                # Warm lightweight detail bundles (include_gaps=False) so first visits are
                # instant.
                for unit in fac_res.get("items", []):
                    uname = unit.get("name")
                    if uname:
                        try:
                            async with maker() as session:
                                await orgunits.orgunit_detail(
                                    session, inst, "faculty", uname, include_gaps=False
                                )
                        except Exception:
                            logger.exception("warm faculty detail %s failed", uname)

                for pub in pub_res.get("items", [])[:10]:
                    pname = pub.get("name")
                    if pname:
                        try:
                            async with maker() as session:
                                await publishers.publisher_detail(
                                    session, inst, pname, include_gaps=False
                                )
                        except Exception:
                            logger.exception("warm publisher detail %s failed", pname)
            # The semantic search ranks this corpus in memory; build it here
            # so no visitor waits for it.
            for inst in insts:
                try:
                    async with maker() as session:
                        await semantic_index.get_corpus(
                            session, institution_id=inst.id, active=True, vouched=True
                        )
                except Exception:
                    logger.exception("warm semantic corpus failed for %s", inst.id)

            logger.info("snapshot warm: %d institution(s)", len(insts))
        except Exception:
            logger.exception("snapshot warm failed")
        # 6h beats the caches' 86400s TTL, and a harvest bump changes the
        # cache_epoch cache key: the next pass rebuilds the new key in the
        # background, so no visitor pays a cold build.
        await asyncio.sleep(SNAPSHOT_REFRESH_INTERVAL_S)


async def _warm_vector_index_task() -> None:
    """Pre-walk the journals HNSW graph once after boot: the first author
    pages after a restart otherwise pay seconds of cold random reads on
    the ~350 MB vector index before it lands in the page cache. Errors
    are logged, never propagated (fresh deployments may have no
    embeddings yet)."""
    if os.environ.get("JB_SKIP_EMBEDDING_WARMUP") == "1":
        return
    await asyncio.sleep(VECTOR_WARM_DELAY_S)
    try:
        from .services.embeddings import warm_journal_vector_index

        async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
            ran = await warm_journal_vector_index(session)
            await session.commit()
        logger.info("vector index warm: %d hnsw search(es)", ran)
    except Exception:
        logger.exception("vector index warm failed")


async def _usage_ip_retention_loop(days: int) -> None:
    """Nightly: null raw usage-event IPs older than `days` (rows and
    country stay). Errors are logged, never propagated."""
    from .services.usage_retention import prune_old_ips

    delay = USAGE_PRUNE_FIRST_DELAY_S
    while True:
        await asyncio.sleep(delay)
        try:
            async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
                nulled = await prune_old_ips(session, days)
            logger.info("usage ip retention: nulled ip on %d event(s)", nulled)
        except Exception:
            logger.exception("usage ip retention run failed")
        # Subsequent runs are a full day apart; only the first waits 60s.
        delay = USAGE_PRUNE_INTERVAL_S


@asynccontextmanager
async def _lifespan(app: FastAPI):
    days = get_settings().usage_retention_days
    # Before the warmers: their builds land in the persistent cache too.
    enable_store(get_engine())
    if os.environ.get("JB_CACHE_STORE_RESET") == "1":
        # A deployment that must change answers at once starts cold.
        await truncate_store()
        await clear_exports()
        await semantic_index.clear_kept()
    task = asyncio.create_task(_usage_ip_retention_loop(days)) if days > 0 else None
    warm_task = asyncio.create_task(_warm_vector_index_task())
    snapshot_task = asyncio.create_task(_warm_snapshots_task())
    yield
    for t in (task, warm_task, snapshot_task):
        if t is not None:
            t.cancel()
            with suppress(asyncio.CancelledError):
                await t
    await disable_store()


def create_app() -> "FastAPI":
    settings = get_settings()
    configure_logging()
    app = FastAPI(title="Journal Browser API", version=__version__, lifespan=_lifespan)
    # Snapshot revalidation innermost (it re-runs the inner app), then
    # rate limit, then CORS, then observability: add_middleware
    # prepends, so the request-id middleware runs before them, even
    # CORS-rejected requests get a request id, and 429s still carry CORS
    # headers. Security headers come last, so they wrap every response.
    app.add_middleware(RevalidateStaleResponses)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-Request-ID",
            "RateLimit-Limit",
            "RateLimit-Remaining",
            "Retry-After",
        ],
    )
    app.add_middleware(RequestObservabilityMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.include_router(api_router)

    # parse_cursor and friends raise ValueError for malformed input; map it
    # to 400. FastAPI's own RequestValidationError (422) handles params it
    # validates at the boundary.
    @app.exception_handler(ValueError)
    async def value_error_to_400(request, exc: ValueError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    _warm_embedding_model()
    return app


app = create_app()
