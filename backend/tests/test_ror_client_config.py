"""Settings, schema, and RorClient credential propagation across all harvest modules."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from journal_browser.config import get_settings, reset_settings_cache
from journal_browser.harvest import journal_host_types, oaforward, publisher_ror, ror
from journal_browser.settings_schema import SETTINGS_REGISTRY, value_for_response


@pytest.fixture(autouse=True)
def _clean_settings(monkeypatch):
    monkeypatch.delenv("JB_ROR_CLIENT_ID", raising=False)
    monkeypatch.delenv("ROR_CLIENT_ID", raising=False)
    monkeypatch.delenv("JB_CONTACT_EMAIL", raising=False)
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.mark.parametrize("env_var", ["JB_ROR_CLIENT_ID", "ROR_CLIENT_ID"])
def test_ror_client_id_loads_from_env(monkeypatch, env_var):
    monkeypatch.setenv(env_var, "ror-id-123")
    reset_settings_cache()
    assert get_settings().ror_client_id == "ror-id-123"


def test_settings_schema_masks_ror_client_id_and_documents_contact_email():
    fields = {f.key: f for f in SETTINGS_REGISTRY}
    assert "ror_client_id" in fields
    ror_field = fields["ror_client_id"]
    assert ror_field.section == "global"
    assert ror_field.type == "secret"
    assert value_for_response(ror_field.type, "secret-id") == "********"
    assert value_for_response(ror_field.type, "") is None

    contact_help = fields["contact_email"].help
    assert "Client-Id" in contact_help
    assert "2,000" in contact_help


def test_settings_yaml_example_documents_ror_client_id():
    example = Path(__file__).resolve().parents[1] / "settings.yaml.example"
    text = example.read_text(encoding="utf-8")
    assert '#ror_client_id: ""' in text


def test_no_hardcoded_ror_5_rps_override_in_backend():
    assert not hasattr(ror, "ROR_REQUESTS_PER_SECOND")
    assert not hasattr(ror, "ROR_CONCURRENCY")
    src_root = Path(__file__).resolve().parents[1] / "src" / "journal_browser"
    for py_file in src_root.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "max_requests_per_second=5.0" not in text, f"hardcoded 5.0 req/s in {py_file}"


class _CaptureRorClient:
    def __init__(self, capture: list[dict[str, Any]], **kw: Any) -> None:
        capture.append(kw)
        self.organizations = self
        self.dumps = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, ror_url: str):
        return SimpleNamespace(names=[SimpleNamespace(value="Test Uni")])

    async def latest(self):
        return SimpleNamespace(version="v1.0", record_id=1, title="ROR", zip_url="https://z/1.zip")


class _FakeResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows

    def scalars(self) -> list[Any]:
        return self._rows


class _FakeSession:
    def __init__(self, *, execute_results: list[Any] | None = None, scalar_value: Any = None):
        self._execute_results = list(execute_results or [])
        self._scalar_value = scalar_value

    async def execute(self, _stmt: Any) -> _FakeResult:
        return _FakeResult(self._execute_results.pop(0) if self._execute_results else [])

    async def scalars(self, _stmt: Any) -> _FakeResult:
        return _FakeResult(self._execute_results.pop(0) if self._execute_results else [])

    async def scalar(self, _stmt: Any) -> Any:
        return self._scalar_value

    async def commit(self) -> None:
        return None


async def test_harvest_ror_passes_ror_client_id_when_configured(monkeypatch):
    monkeypatch.setenv("JB_ROR_CLIENT_ID", "cid-ror")
    monkeypatch.setenv("JB_CONTACT_EMAIL", "ops@example.org")
    reset_settings_cache()

    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(ror, "RorClient", lambda **kw: _CaptureRorClient(captured, **kw))

    class _NoopIngest:
        def __init__(self, _session: Any) -> None: ...
        async def start_run(self, *a: Any, **kw: Any) -> None: ...
        async def finish_run(self, *a: Any, **kw: Any) -> None: ...

    async def _fake_paced(_get: Any, ids: list[str]):
        return dict.fromkeys(ids), {}

    monkeypatch.setattr(ror, "IngestSession", _NoopIngest)
    monkeypatch.setattr(ror, "paced_single_gets", _fake_paced)

    session = _FakeSession(execute_results=[[("006hf6230",)]])
    await ror.harvest_ror(cast(Any, session))

    assert captured == [{"mailto": "ops@example.org", "client_id": "cid-ror"}]


async def test_refresh_ror_dump_passes_ror_client_id_when_configured(monkeypatch, tmp_path):
    monkeypatch.setenv("JB_ROR_CLIENT_ID", "cid-dump")
    monkeypatch.setenv("JB_CONTACT_EMAIL", "ops@example.org")
    reset_settings_cache()

    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(ror, "RorClient", lambda **kw: _CaptureRorClient(captured, **kw))

    existing_file = tmp_path / "v1.0.zip"
    existing_file.write_bytes(b"zip")
    session = _FakeSession(scalar_value=SimpleNamespace(path=str(existing_file)))
    result = await ror.refresh_ror_dump(cast(Any, session))

    assert result is None
    assert captured == [{"mailto": "ops@example.org", "client_id": "cid-dump"}]


async def test_oaforward_passes_ror_client_id_when_configured(monkeypatch):
    monkeypatch.setenv("JB_ROR_CLIENT_ID", "cid-oaforward")
    monkeypatch.setenv("JB_CONTACT_EMAIL", "ops@example.org")
    reset_settings_cache()

    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(oaforward, "RorClient", lambda **kw: _CaptureRorClient(captured, **kw))

    inst = SimpleNamespace(
        id=1, name="University of Twente", short_name="Twente", ror="https://ror.org/006hf6230"
    )
    session = _FakeSession(execute_results=[[inst]])
    names = await oaforward.institution_names(cast(Any, session))

    assert "test uni" in names
    assert captured == [{"mailto": "ops@example.org", "client_id": "cid-oaforward"}]


async def test_journal_host_types_passes_ror_client_id_when_configured(monkeypatch):
    monkeypatch.setenv("JB_ROR_CLIENT_ID", "cid-jht")
    monkeypatch.setenv("JB_CONTACT_EMAIL", "ops@example.org")
    reset_settings_cache()

    captured: list[dict[str, Any]] = []

    class _NoopClient:
        def __init__(self, *a: Any, **kw: Any) -> None: ...
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    async def _run_body(_src, _et, _fp, _cfg, body, _sess):
        return await body(SimpleNamespace())

    async def _pool(_sess):
        return [SimpleNamespace(issn_l="1234-5678")]

    async def _hosts(_sess, _pool_rows):
        return {"1234-5678": "P1"}

    async def _budget_ok(_stage, _stats):
        return True

    async def _resolve(_oa, _ror, _wd, _hosts_map, _stats):
        return {}

    async def _write(*a: Any, **kw: Any) -> None:
        return None

    monkeypatch.setattr(journal_host_types, "run_harvest", _run_body)
    monkeypatch.setattr(journal_host_types, "_pool", _pool)
    monkeypatch.setattr(journal_host_types, "_hosts", _hosts)
    monkeypatch.setattr(journal_host_types, "openalex_budget_ok", _budget_ok)
    monkeypatch.setattr(journal_host_types, "_resolve", _resolve)
    monkeypatch.setattr(journal_host_types, "_write", _write)
    monkeypatch.setattr(journal_host_types, "OpenAlexClient", _NoopClient)
    monkeypatch.setattr(journal_host_types, "WikidataClient", _NoopClient)
    monkeypatch.setattr(
        journal_host_types, "RorClient", lambda **kw: _CaptureRorClient(captured, **kw)
    )

    await journal_host_types.harvest_journal_host_types(cast(Any, _FakeSession()))

    assert captured == [{"mailto": "ops@example.org", "client_id": "cid-jht"}]


async def test_publisher_ror_passes_ror_client_id_when_configured_and_omits_when_unset(
    monkeypatch,
):
    async def _run_body(_src, _et, _fp, _cfg, body, _sess):
        return await body(SimpleNamespace(commit=_noop_async))

    async def _noop_async() -> None:
        return None

    async def _match_one(*a: Any, **kw: Any) -> None:
        return None

    monkeypatch.setattr(publisher_ror, "run_harvest", _run_body)
    monkeypatch.setattr(publisher_ror, "_match_one", _match_one)

    pub = SimpleNamespace(id=1, name="Test Press", ror_id=None)

    # Configured: passes client_id
    monkeypatch.setenv("JB_ROR_CLIENT_ID", "cid-pub")
    monkeypatch.setenv("JB_CONTACT_EMAIL", "ops@example.org")
    reset_settings_cache()
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(publisher_ror, "RorClient", lambda **kw: _CaptureRorClient(captured, **kw))
    await publisher_ror.harvest_publisher_ror(cast(Any, _FakeSession(execute_results=[[pub], []])))
    assert captured == [{"mailto": "ops@example.org", "client_id": "cid-pub"}]

    # Unset: omits client_id so simple factories like _FakeRor(mailto=None) stay compatible
    monkeypatch.delenv("JB_ROR_CLIENT_ID", raising=False)
    reset_settings_cache()
    seen_mailto: list[str | None] = []

    class _MailtoOnlyRor:
        def __init__(self, mailto: str | None = None) -> None:
            seen_mailto.append(mailto)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(publisher_ror, "RorClient", _MailtoOnlyRor)
    await publisher_ror.harvest_publisher_ror(cast(Any, _FakeSession(execute_results=[[pub], []])))
    assert seen_mailto == ["ops@example.org"]
