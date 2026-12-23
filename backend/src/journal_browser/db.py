from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from .config import get_settings

_engine = None
_sessionmaker = None
_inner_engine = None

#: More than the parallel queries that may hold one of these while they
#: need another (concurrency.QUERY_CONCURRENCY), so a cache read always
#: finds one.
INNER_POOL_SIZE = 10


def _create_engine(pool_size: int, max_overflow: int) -> AsyncEngine:
    settings = get_settings()
    return create_async_engine(
        settings.database_url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=settings.db_pool_timeout,
        connect_args={"server_settings": {"statement_timeout": str(settings.statement_timeout_ms)}},
    )


def get_engine():
    global _engine, _sessionmaker
    if _engine is None:
        settings = get_settings()
        _engine = _create_engine(settings.db_pool_size, settings.db_max_overflow)
        _sessionmaker = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def get_inner_engine() -> AsyncEngine:
    """The pool for a second connection that a request needs while its own
    session holds one: parallel queries and the persistent cache. From one
    shared pool, 30 requests that each hold a connection and wait for
    another block every request of the site (2026-12-23)."""
    global _inner_engine
    if _inner_engine is None:
        _inner_engine = _create_engine(INNER_POOL_SIZE, 0)
    return _inner_engine


async def dispose_engines() -> None:
    """Close both pools; the next use opens new ones."""
    global _engine, _sessionmaker, _inner_engine
    for engine in (_engine, _inner_engine):
        if engine is not None:
            await engine.dispose()
    _engine = _sessionmaker = _inner_engine = None


async def get_session() -> AsyncIterator[AsyncSession]:
    get_engine()
    assert _sessionmaker is not None, "get_engine() must initialize the sessionmaker"
    async with _sessionmaker() as session:
        yield session
