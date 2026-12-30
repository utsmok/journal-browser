"""Unit tests for OpenAIRE OAuth config, API version wiring, and V3/V4 fact extraction."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import SecretStr

from journal_browser.config import Settings, get_settings, reset_settings_cache
from journal_browser.harvest import (
    common,
    funders,
    openaire,
    openaire_enrich,
    openaire_facts,
    openaire_links,
    openaire_persons,
    research_outputs,
)


@pytest.fixture(autouse=True)
def _reset_settings_after_test():
    yield
    reset_settings_cache()


def _clear_openaire_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "JB_OPENAIRE_CLIENT_ID",
        "OPENAIRE_CLIENT_ID",
        "JB_OPENAIRE_CLIENT_SECRET",
        "OPENAIRE_CLIENT_SECRET",
        "JB_OPENAIRE_REFRESH_TOKEN",
        "OPENAIRE_REFRESH_TOKEN",
        "JB_OPENAIRE_API_VERSION",
        "OPENAIRE_API_VERSION",
        "JB_CONTACT_EMAIL",
    ):
        monkeypatch.delenv(var, raising=False)
    reset_settings_cache()


def test_openaire_settings_defaults_and_env_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_openaire_env(monkeypatch)
    s_default = Settings(_env_file=None)
    assert s_default.openaire_client_id == ""
    assert s_default.openaire_client_secret is None
    assert s_default.openaire_refresh_token is None
    assert s_default.openaire_api_version == "v4"

    # Bare OPENAIRE_* env vars are accepted.
    monkeypatch.setenv("OPENAIRE_CLIENT_ID", "cid-bare")
    monkeypatch.setenv("OPENAIRE_CLIENT_SECRET", "super-secret-bare")
    monkeypatch.setenv("OPENAIRE_REFRESH_TOKEN", "refresh-token-bare")
    monkeypatch.setenv("OPENAIRE_API_VERSION", "v3")
    s_bare = Settings(_env_file=None)
    assert s_bare.openaire_client_id == "cid-bare"
    assert isinstance(s_bare.openaire_client_secret, SecretStr)
    assert s_bare.openaire_client_secret.get_secret_value() == "super-secret-bare"
    assert isinstance(s_bare.openaire_refresh_token, SecretStr)
    assert s_bare.openaire_refresh_token.get_secret_value() == "refresh-token-bare"
    assert s_bare.openaire_api_version == "v3"

    # JB_OPENAIRE_* takes precedence over bare OPENAIRE_*.
    monkeypatch.setenv("JB_OPENAIRE_CLIENT_ID", "cid-jb")
    monkeypatch.setenv("JB_OPENAIRE_CLIENT_SECRET", "super-secret-jb")
    monkeypatch.setenv("JB_OPENAIRE_REFRESH_TOKEN", "refresh-token-jb")
    monkeypatch.setenv("JB_OPENAIRE_API_VERSION", "v4")
    reset_settings_cache()
    s_jb = get_settings()
    assert s_jb.openaire_client_id == "cid-jb"
    assert s_jb.openaire_client_secret is not None
    assert s_jb.openaire_client_secret.get_secret_value() == "super-secret-jb"
    assert s_jb.openaire_refresh_token is not None
    assert s_jb.openaire_refresh_token.get_secret_value() == "refresh-token-jb"
    assert s_jb.openaire_api_version == "v4"

    # Secrets must not appear in repr() or JSON dumps.
    assert "super-secret-jb" not in repr(s_jb)
    assert "refresh-token-jb" not in repr(s_jb)
    dumped = s_jb.model_dump(mode="json")
    assert "super-secret-jb" not in str(dumped)
    assert "refresh-token-jb" not in str(dumped)


def test_openaire_client_helper_forwards_credentials_and_api_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_openaire_env(monkeypatch)
    seen: list[dict[str, Any]] = []

    class _StubClient:
        def __init__(self, **kwargs: Any) -> None:
            seen.append(kwargs)

    # Default anonymous + v4 omits credentials and api_version.
    monkeypatch.setenv("JB_CONTACT_EMAIL", "ops@example.org")
    reset_settings_cache()
    common.openaire_client(client_cls=cast(Any, _StubClient))
    assert seen[-1] == {"mailto": "ops@example.org"}

    # Configured OAuth + v3 forwards all credentials and api_version="v3".
    monkeypatch.setenv("JB_OPENAIRE_CLIENT_ID", "my-client")
    monkeypatch.setenv("JB_OPENAIRE_CLIENT_SECRET", "my-secret")
    monkeypatch.setenv("JB_OPENAIRE_REFRESH_TOKEN", "my-refresh")
    monkeypatch.setenv("JB_OPENAIRE_API_VERSION", "v3")
    reset_settings_cache()
    common.openaire_client(client_cls=cast(Any, _StubClient))
    assert seen[-1] == {
        "mailto": "ops@example.org",
        "client_id": "my-client",
        "client_secret": "my-secret",
        "refresh_token": "my-refresh",
        "api_version": "v3",
    }

    # Explicit api_version="v4" override forwards api_version="v4" when setting is "v3".
    common.openaire_client(api_version="v4", client_cls=cast(Any, _StubClient))
    assert seen[-1]["api_version"] == "v4"
    assert seen[-1]["client_id"] == "my-client"
    assert seen[-1]["client_secret"] == "my-secret"
    assert seen[-1]["refresh_token"] == "my-refresh"


def test_all_six_harvest_sites_use_openaire_client_helper() -> None:
    """Verify every OpenAIRE harvest module imports and routes through openaire_client."""
    for module in (
        openaire,
        openaire_enrich,
        openaire_links,
        openaire_persons,
        funders,
        research_outputs,
    ):
        assert getattr(module, "openaire_client", None) is common.openaire_client


@pytest.mark.asyncio
async def test_funder_streams_pins_v4_while_sweep_uses_configured_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_openaire_funder_sweep respects openaire_api_version; harvest_openaire_funder_streams
    pins api_version='v4' so projects.facets() stays functional even when v3 is configured."""
    _clear_openaire_env(monkeypatch)
    monkeypatch.setenv("JB_OPENAIRE_CLIENT_ID", "funder-cid")
    monkeypatch.setenv("JB_OPENAIRE_CLIENT_SECRET", "funder-secret")
    monkeypatch.setenv("JB_OPENAIRE_API_VERSION", "v3")
    reset_settings_cache()

    seen: list[dict[str, Any]] = []

    class _FakeProjects:
        async def search(self, **kwargs: Any) -> Any:
            return SimpleNamespace(
                results=[
                    SimpleNamespace(
                        fundings=[],
                        funding=SimpleNamespace(
                            funder=SimpleNamespace(
                                id="nwo_________::NWO",
                                shortname="NWO",
                                name="Dutch Research Council",
                                jurisdiction=SimpleNamespace(code="NL"),
                                pid=None,
                                model_dump=lambda: {"id": "nwo_________::NWO"},
                            )
                        ),
                    )
                ]
            )

        async def facets(self, *args: Any, **kwargs: Any) -> dict[str, dict[str, int]]:
            return {"funding.level0.id": {"nwo_________::NWO::Veni": 42}}

    class _FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            seen.append(kwargs)
            self.projects = _FakeProjects()

        async def __aenter__(self) -> _FakeClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

    class _FakeResult:
        def __init__(self, rows: list[tuple[str, str]]) -> None:
            self._rows = rows

        def all(self) -> list[tuple[str, str]]:
            return self._rows

    class _FakeSession:
        async def execute(self, *args: Any, **kwargs: Any) -> _FakeResult:
            return _FakeResult([("NWO", "nwo_________::NWO")])

        async def flush(self) -> None:
            return None

        async def commit(self) -> None:
            return None

    async def _fake_upsert(*args: Any, **kwargs: Any) -> int:
        return 1

    async def _fake_refresh_links(*args: Any, **kwargs: Any) -> int:
        return 0

    monkeypatch.setattr(funders, "OpenAireClient", _FakeClient)
    monkeypatch.setattr(funders, "OPENAIRE_FUNDER_CODES", ("NWO",))
    monkeypatch.setattr(funders, "_upsert", _fake_upsert)
    monkeypatch.setattr(funders, "refresh_funder_links", _fake_refresh_links)

    await funders._openaire_funder_sweep(cast(Any, _FakeSession()))

    assert len(seen) == 2
    # First call: _openaire_funder_sweep uses configured v3 + OAuth creds.
    assert seen[0]["api_version"] == "v3"
    assert seen[0]["client_id"] == "funder-cid"
    assert seen[0]["client_secret"] == "funder-secret"
    # Second call: harvest_openaire_funder_streams pins v4 for facets() + OAuth creds.
    assert seen[1]["api_version"] == "v4"
    assert seen[1]["client_id"] == "funder-cid"
    assert seen[1]["client_secret"] == "funder-secret"


def test_openaire_facts_from_payload_supports_v3_and_v4_shapes() -> None:
    """facts_from_payload handles both V3 and V4 OpenAIRE ResearchProduct payloads."""
    v4_payload = {
        "indicators": {"usageCounts": {"views": 10, "downloads": 4}},
        "bestAccessRight": {"label": "OPEN"},
        "openAccessColor": "gold",
        "isInDiamondJournal": True,
        "embargoEndDate": "2027-03-15",
        "license": "CC-BY-4.0",
        "open_access_url": "https://example.org/v4.pdf",
        "descriptions": [
            "Long-standing open questions in catalysis remain unsolved. "
            "This work demonstrates a new route."
        ],
        "instances": [
            {
                "accessRight": {"code": "OPEN", "label": "OPEN"},
                "license": "CC-BY-4.0",
                "urls": ["https://example.org/v4.pdf"],
            }
        ],
    }
    v3_payload = {
        "indicators": {"usageCounts": {"views": 7, "downloads": 2}},
        "bestAccessRight": {"label": "EMBARGO"},
        "openAccessColor": "bronze",
        "inDiamondJournal": True,
        "license": "CC-BY-4.0",
        "open_access_url": "https://example.org/v3.pdf",
        "descriptions": [
            "A comprehensive study of V3 OpenAIRE graph responses and how facts derive cleanly."
        ],
        "instances": [
            {
                "accessRight": {"code": "OPEN", "label": "OPEN"},
                "license": "CC-BY-4.0",
                "urls": ["https://example.org/v3.pdf"],
                "embargoEndDate": "2028-06-01",
            }
        ],
    }

    v4_facts = openaire_facts.facts_from_payload(v4_payload)
    assert v4_facts["views"] == 10
    assert v4_facts["downloads"] == 4
    assert v4_facts["diamond"] is True
    assert v4_facts["embargo_end"] == date(2027, 3, 15)
    assert v4_facts["oa_url"] == "https://example.org/v4.pdf"
    assert v4_facts["abstract"] is not None

    v3_facts = openaire_facts.facts_from_payload(v3_payload)
    assert v3_facts["views"] == 7
    assert v3_facts["downloads"] == 2
    assert v3_facts["diamond"] is True
    assert v3_facts["embargo_end"] == date(2028, 6, 1)
    assert v3_facts["oa_url"] == "https://example.org/v3.pdf"
    assert v3_facts["abstract"] is not None
