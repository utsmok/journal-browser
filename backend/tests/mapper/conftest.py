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


@pytest.fixture
async def mapper_client(client, monkeypatch):
    """The API client with the mapper flag on and lookups offline (the
    same shape as test_api.mapper_client; shared by the stage tests)."""
    monkeypatch.setenv("JB_ENABLE_MAPPER", "true")
    from journal_browser.config import reset_settings_cache

    reset_settings_cache()
    from journal_browser.services.mapper import clients, works

    async def _no_client(*a, **k):
        return None

    monkeypatch.setattr(works.mapper_clients, "openalex", _no_client)
    monkeypatch.setattr(clients, "openalex", _no_client)
    monkeypatch.setattr(works, "make_canon", _offline_canon)
    yield client
    reset_settings_cache()


def _offline_canon(sources):
    from .helpers import FakeCanon

    return FakeCanon([])
