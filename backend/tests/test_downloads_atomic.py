"""The bibliofabric download path behind fetch_bytes/download_to_landing:
an interrupted download leaves no partial landing file, a finished one is
recorded content-addressed and deduplicated."""

from typing import cast

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import requires_db
from journal_browser.harvest import common
from journal_browser.harvest.common import download_to_landing, fetch_bytes
from journal_browser.ingest import IngestSession


def _patch_transport(monkeypatch, handler) -> list[str]:
    """Route common._download_client through a mock transport; returns the
    download client's request paths."""
    paths: list[str] = []
    real = common.BaseApiClient

    def factory(**kwargs):
        kwargs["http_client"] = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return real(**kwargs)

    monkeypatch.setattr(common, "BaseApiClient", factory)
    return paths


def _broken_stream():
    yield b"partial bytes"
    raise httpx.ReadError("connection cut mid-body")


async def test_interrupted_download_leaves_no_partial_file(tmp_path, monkeypatch):
    """A body cut mid-stream raises, cleans its temporary file, and leaves
    the landing dir empty — both for the raw fetch and the landing copy."""
    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    from journal_browser.config import reset_settings_cache

    reset_settings_cache()
    _patch_transport(monkeypatch, lambda request: httpx.Response(200, content=_broken_stream()))
    downloads = tmp_path / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)

    with pytest.raises(Exception):  # noqa: B017  bibliofabric maps this to NetworkError
        await fetch_bytes("https://upstream.test/file.csv", retries=1)
    with pytest.raises(Exception):  # noqa: B017
        await download_to_landing(
            cast(AsyncSession, None),
            cast(IngestSession, None),
            "test",
            "export",
            "https://upstream.test/file.csv",
            ".csv",
        )

    assert list(downloads.iterdir()) == []


@requires_db
async def test_download_to_landing_records_and_dedupes(db, tmp_path, monkeypatch):
    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    from journal_browser.config import reset_settings_cache

    reset_settings_cache()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"id,name\n1,one\n")

    _patch_transport(monkeypatch, handler)

    ingest = IngestSession(db)
    await ingest.start_run("test", "file", "once", {})

    data, is_new = await download_to_landing(
        db, ingest, "test", "export", "https://upstream.test/file.csv", ".csv"
    )
    assert (data, is_new) == (b"id,name\n1,one\n", True)

    landing = tmp_path / "test" / "export"
    files = list(landing.iterdir())
    assert len(files) == 1 and files[0].suffix == ".csv"
    # The temporary download file is gone after the landing copy exists.
    assert list((tmp_path / "downloads").iterdir()) == []

    data2, is_new2 = await download_to_landing(
        db, ingest, "test", "export", "https://upstream.test/file.csv", ".csv"
    )
    assert (data2, is_new2) == (b"id,name\n1,one\n", False)
    assert len(list(landing.iterdir())) == 1
