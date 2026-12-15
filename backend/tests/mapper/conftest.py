"""Mapper-test-only fixtures: the global engine must not cross event loops."""

import pytest


@pytest.fixture(autouse=True)
async def _fresh_global_engine():
    """jobs/clients build sessions through the module-global engine; a
    pooled asyncpg connection created on one test's loop breaks on the
    next test's loop. Dispose it after every mapper test."""
    yield
    from journal_browser import db

    if db._engine is not None:
        await db._engine.dispose()
    db._engine = None
    db._sessionmaker = None
