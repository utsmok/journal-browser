"""Mapper-test-only fixtures."""

import pytest


@pytest.fixture(autouse=True)
def _signed_in():
    """The stage tests are about the stages: they skip the admin login."""
    from journal_browser.main import app
    from journal_browser.routers.admin.auth import require_admin

    app.dependency_overrides[require_admin] = lambda: None
    yield
    app.dependency_overrides.pop(require_admin, None)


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
