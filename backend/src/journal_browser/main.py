import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager, suppress
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__, warm
from .config import get_settings
from .db import get_engine, get_inner_engine, get_session
from .logging_setup import REQUEST_ID_HEADER, configure_logging, new_request_id, request_id_ctx
from .queries import cache_epoch
from .ratelimit import RateLimitMiddleware
from .routers import (
    admin,
    api_docs,
    authors,
    bibliodiversity,
    citations,
    cited,
    collaborations,
    deal_export,
    deals,
    discrepancies_public,
    docs,
    dumps_public,
    feedback,
    funders,
    institutions,
    journals,
    mapper,
    meta,
    orgunits,
    publishers,
    usage,
)
from .services.cache import (
    SNAPSHOT_TTL,
    disable_store,
    enable_store,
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
# Literature mapper before the scoped router, same reason as /admin: the
# whole surface 404s while JB_ENABLE_MAPPER is off.
api_router.include_router(mapper.router)
# The national deals export before the scoped router, same reason as
# /admin: /api/v1/deals/export must not be captured by /{institution_code}.
api_router.include_router(deal_export.router)
# The public discrepancies report and the CC BY-SA 4.0 dump files before the
# scoped router: /public and /dumps must not be captured by
# /{institution_code}.
api_router.include_router(discrepancies_public.router)
api_router.include_router(dumps_public.router)
# Institution-scoped surface: /api/v1/{code}/journals|deals|meta/...
scoped_router = APIRouter(prefix="/{institution_code}")
scoped_router.include_router(journals.router)
scoped_router.include_router(bibliodiversity.router)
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
            logger.info(
                "%s %s -> %s (%s ms)",
                scope.get("method", "-"),
                scope.get("path", "-"),
                status if status is not None else "no-response",
                elapsed_ms,
            )
            request_id_ctx.reset(token)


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
#: A harvest run bumps cache_epoch as it closes, and a wave runs several
#: one after another. A pass waits this long for the last bump of a wave.
WARM_SETTLE_S = 5 * 60
WARM_POLL_INTERVAL_S = 30
#: A pass that raised is not started again at once.
WARM_FAILURE_RETRY_S = 10 * 60
SNAPSHOT_REFRESH_INTERVAL_S = 6 * 3600


async def _warm_snapshots_task(app: ASGIApp) -> None:
    """Build the default views after boot, after every harvest wave, and
    again every six hours. warm.py has the requests and the rule."""
    # Boot warmers skip wholesale in CI and offline dumps.
    if os.environ.get("JB_SKIP_EMBEDDING_WARMUP") == "1":
        return
    await asyncio.sleep(SNAPSHOT_WARM_DELAY_S)
    schedule = warm.WarmSchedule(settle_s=WARM_SETTLE_S, refresh_s=SNAPSHOT_REFRESH_INTERVAL_S)
    while True:
        delay = WARM_POLL_INTERVAL_S
        try:
            async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
                epoch = await cache_epoch(session)
            pass_started = time.monotonic()
            if schedule.due(pass_started, epoch):
                max_age_s = (
                    max(60.0, SNAPSHOT_TTL - SNAPSHOT_REFRESH_INTERVAL_S)
                    if schedule.is_periodic_refresh(epoch)
                    else None
                )
                await warm.warm_pass(app, max_age_s=max_age_s)
                schedule.done(pass_started, epoch)
        except Exception:
            logger.exception("snapshot warm failed")
            delay = WARM_FAILURE_RETRY_S
        await asyncio.sleep(delay)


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
    enable_store(get_inner_engine())
    if get_settings().enable_mapper:
        from .services.mapper import clients as mapper_clients
        from .services.mapper import jobs as mapper_jobs

        # Jobs of a previous process can no longer run; the user restarts
        # them. The pooled clients and the request log flush on shutdown.
        _mapper_shutdown = mapper_clients.close_all
        try:
            async with async_sessionmaker(get_engine(), expire_on_commit=False)() as session:
                interrupted = await mapper_jobs.mark_interrupted(session)
            if interrupted:
                logger.info("mapper: %d job(s) marked interrupted", interrupted)
        except Exception:
            logger.exception("mapper job interruption sweep failed")
    else:
        _mapper_shutdown = None
    if os.environ.get("JB_CACHE_STORE_RESET") == "1":
        # A deployment that must change answers at once starts cold.
        await truncate_store()
        await clear_exports()
        await semantic_index.clear_kept()
    task = asyncio.create_task(_usage_ip_retention_loop(days)) if days > 0 else None
    warm_task = asyncio.create_task(_warm_vector_index_task())
    snapshot_task = asyncio.create_task(_warm_snapshots_task(app))
    yield
    for t in (task, warm_task, snapshot_task):
        if t is not None:
            t.cancel()
            with suppress(asyncio.CancelledError):
                await t
    if _mapper_shutdown is not None:
        with suppress(Exception):
            await _mapper_shutdown()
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

    # The mapper raises BudgetExceeded when a project drew its daily
    # server-key OpenAlex budget; every mapper endpoint answers 402 with
    # the machine-readable detail the UI keys on.
    from .services.mapper.clients import BudgetExceeded

    @app.exception_handler(BudgetExceeded)
    async def budget_exceeded_to_402(request, exc: BudgetExceeded):
        return JSONResponse(status_code=402, content={"detail": "openalex_budget"})

    _warm_embedding_model()
    return app


app = create_app()
