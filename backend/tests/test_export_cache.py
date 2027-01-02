"""CSV exports kept as files (services/export_cache.py): a document is
built once per key and sent as a file afterwards, a file of another build
is served and rebuilt in the background, and a directory that cannot be
written costs the visitor nothing."""

import asyncio
import importlib
import os
import time
from pathlib import Path

import pytest
from fastapi.responses import FileResponse, StreamingResponse

from conftest import requires_db
from journal_browser.config import get_settings, reset_settings_cache
from journal_browser.services import cache, export_cache

KEY = ("export", "trend", 1)
NAME = "ut-trend.csv"


@pytest.fixture
async def landing():
    """An empty export directory for one test."""
    await export_cache.clear_exports()
    cache._stale_keys.clear()
    yield export_cache.directory
    await export_cache.clear_exports()


@pytest.fixture
def cited_on(monkeypatch):
    monkeypatch.setenv("JB_ENABLE_CITED_WORKS", "true")
    reset_settings_cache()
    yield
    monkeypatch.undo()
    reset_settings_cache()


def _stream(body: str) -> StreamingResponse:
    """A CSV document as csv_response() sends one: text chunks."""
    lines = body.splitlines(keepends=True)

    async def chunks():
        for line in lines:
            yield line

    return StreamingResponse(
        chunks(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{NAME}"'},
    )


async def _send(response, hang_up_after: int | None = None) -> tuple[dict[str, str], bytes]:
    """Run a response through ASGI as a server does: its headers and body.
    With hang_up_after the visitor is gone once that many body chunks
    went, and the server side learns it from its failing send()."""
    messages: list[dict] = []
    never = asyncio.Event()

    async def receive():
        await never.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        messages.append(message)
        sent = [m for m in messages if m["type"] == "http.response.body"]
        if hang_up_after is not None and len(sent) == hang_up_after:
            raise RuntimeError("visitor gone")

    await response(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "asgi": {"version": "3.0", "spec_version": "2.3"},
        },
        receive,
        send,
    )
    headers = {k.decode(): v.decode() for k, v in messages[0]["headers"]}
    return headers, b"".join(m.get("body", b"") for m in messages[1:])


def _kept_path(root: Path, key=KEY) -> Path:
    token = cache.digest(key)
    return root / token[:2] / f"{token}.{cache.current_build()}.csv"


def _files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


async def test_document_is_kept_and_sent_as_a_file(landing):
    """The first request streams every byte as before and the file lands
    complete; the next request sends the file with the same headers."""
    first = export_cache.export_keep(KEY, _stream("a,b\n1,2\n"))
    headers, body = await _send(first)
    assert (headers["content-disposition"], body) == (
        'attachment; filename="ut-trend.csv"',
        b"a,b\n1,2\n",
    )
    assert _files(landing()) == [_kept_path(landing())]

    second = await export_cache.export_hit(KEY, NAME)
    assert isinstance(second, FileResponse)
    assert second.path == _kept_path(landing())
    headers, body = await _send(second)
    assert headers["content-disposition"] == 'attachment; filename="ut-trend.csv"'
    assert headers["content-type"].startswith("text/csv")
    assert int(headers["content-length"]) == len(b"a,b\n1,2\n")
    assert body == b"a,b\n1,2\n"
    assert await export_cache.export_hit(("export", "trend", 2), NAME) is None  # another key


async def test_expired_document_is_a_miss(landing):
    """Older than the snapshot TTL, the file is built again and replaced."""
    await _send(export_cache.export_keep(KEY, _stream("old\n")))
    old = time.time() - cache.SNAPSHOT_TTL - 1
    os.utime(_kept_path(landing()), (old, old))
    assert await export_cache.export_hit(KEY, NAME) is None
    await _send(export_cache.export_keep(KEY, _stream("new\n")))
    assert _kept_path(landing()).read_bytes() == b"new\n"


async def test_file_of_another_build_is_served_until_rebuilt(landing):
    """What a deployment leaves behind: the file carries another build.
    It is served and flagged; the background re-run skips it, builds the
    document again, and the other build's file goes."""
    await _send(export_cache.export_keep(KEY, _stream("before\n")))
    other = _kept_path(landing()).with_name(f"{cache.digest(KEY)}.{'0' * 12}.csv")
    _kept_path(landing()).rename(other)

    served = await export_cache.export_hit(KEY, NAME)
    assert isinstance(served, FileResponse) and served.path == other
    assert KEY in cache._stale_keys
    assert cache.stale_served()

    cache.mark_revalidating()
    assert await export_cache.export_hit(KEY, NAME) is None
    await _send(export_cache.export_keep(KEY, _stream("after\n")))
    assert KEY not in cache._stale_keys
    assert _files(landing()) == [_kept_path(landing())]
    assert _kept_path(landing()).read_bytes() == b"after\n"
    cache.unmark_stale(KEY)


async def test_interrupted_document_leaves_no_file(landing):
    """A visitor who hangs up mid-document: nothing half-written stays."""
    response = export_cache.export_keep(KEY, _stream("a\nb\nc\n"))
    with pytest.raises((RuntimeError, ExceptionGroup), match="visitor gone"):
        await _send(response, hang_up_after=1)
    assert _files(landing()) == []
    assert await export_cache.export_hit(KEY, NAME) is None


async def test_unwritable_directory_streams_the_document(landing, monkeypatch, tmp_path):
    """No directory, no cache: the document streams as before."""
    blocker = tmp_path / "file"
    blocker.write_text("")
    monkeypatch.setattr(get_settings(), "landing_dir", str(blocker / "landing"))
    monkeypatch.setattr(export_cache, "_directory", None)
    monkeypatch.setattr(export_cache, "_unusable", False)
    response = _stream("a,b\n")
    assert export_cache.export_keep(KEY, response) is response
    assert await export_cache.export_hit(KEY, NAME) is None
    _, body = await _send(response)
    assert body == b"a,b\n"
    assert not (blocker / "landing").exists()


async def test_prune_forgets_old_and_over_cap_documents(landing, monkeypatch):
    monkeypatch.setattr(export_cache, "EXPORT_MAX_BYTES", 1000)
    now = time.time()

    def file(name: str, size: int, age: float) -> Path:
        path = landing() / name
        path.write_bytes(b"x" * size)
        os.utime(path, (now - age, now - age))
        return path

    expired = file("a.1.csv", 10, cache.STORE_RETENTION.total_seconds() + 1)
    abandoned = file("b.1.csv.tmp", 10, export_cache.UNFINISHED_TTL + 1)
    oldest = file("c.1.csv", 600, 300)
    newest = file("d.1.csv", 500, 200)
    export_cache._prune(landing())
    assert not expired.exists() and not abandoned.exists()
    assert not oldest.exists()  # 1100 bytes together: over the 1000 cap
    assert newest.exists()


async def test_prune_runs_once_per_interval(landing, monkeypatch):
    """A crawler downloads exports by the thousand: the cost of one must
    not grow with the number of files the others left (2027-01-02)."""
    pruned = []
    monkeypatch.setattr(export_cache, "_prune", pruned.append)
    monkeypatch.setattr(export_cache, "_pruned_at", float("-inf"))
    for n in range(3):
        await _send(export_cache.export_keep(("export", "trend", n), _stream("a\n")))
    assert pruned == [landing()]
    assert len(_files(landing())) == 3


async def _settle_revalidation() -> None:
    if cache._revalidate_tasks:
        await asyncio.gather(*list(cache._revalidate_tasks))


@requires_db
async def test_csv_request_is_answered_from_the_file_after_the_first(
    client, db, institution_factory, cited_on, monkeypatch
):
    """The second GET of an export runs no query: it sends the file the
    first one kept, byte for byte."""
    trend = importlib.import_module("journal_browser.services.cited.trend")
    await institution_factory(code="ut")
    await db.commit()
    url = "/api/v1/ut/cited/trend.csv"
    first = await client.get(url)
    assert first.status_code == 200 and "content-length" not in first.headers

    calls = []

    async def counted(*args, **kwargs):
        calls.append(1)
        raise AssertionError("the kept file must answer without building the document")

    monkeypatch.setattr(trend, "trend", counted)
    second = await client.get(url)
    assert second.status_code == 200
    assert "content-length" in second.headers
    assert second.content == first.content


@requires_db
async def test_get_of_another_build_file_is_rerun_in_the_background(
    client, db, institution_factory, cited_on
):
    """The middleware: the visitor gets the previous build's file at once,
    and the same GET runs again in the background, so the file ends up
    with this build's name."""
    await institution_factory(code="ut")
    await db.commit()
    url = "/api/v1/ut/cited/trend.csv"
    assert (await client.get(url)).status_code == 200
    root = export_cache.directory()
    assert root is not None
    [kept] = _files(root)
    stale = kept.with_name(f"{kept.name.split('.')[0]}.{'0' * 12}.csv")
    kept.rename(stale)

    served = await client.get(url)
    assert served.status_code == 200
    await _settle_revalidation()
    [path] = _files(root)
    assert path.name.endswith(f".{cache.current_build()}.csv")


async def test_clear_exports_removes_files_before_directory_initialized(monkeypatch, tmp_path):
    monkeypatch.setattr(get_settings(), "landing_dir", str(tmp_path))
    monkeypatch.setattr(export_cache, "_directory", None)
    exports_dir = tmp_path / "cache" / "exports"
    exports_dir.mkdir(parents=True)
    (exports_dir / "stale.000000000000.csv").write_text("a,b\n")

    await export_cache.clear_exports()
    assert not exports_dir.exists()
