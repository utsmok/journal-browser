"""The landing audit: one verdict per file state, and the repair path."""

import hashlib
from types import SimpleNamespace

import pytest
from jobs import audit_landing
from sqlalchemy import select

from conftest import requires_db
from journal_browser.models import RawFile
from journal_browser.services import landing_audit
from journal_browser.services.landing_audit import LFS_POINTER, verdict

DATA = b"col1,col2\n1,2\n"
STUB = LFS_POINTER + b"\noid sha256:abc\nsize 123\n"
NO_MISMATCH = {"size_mismatch": 0, "hash_mismatch": 0}


def _row(source_pk: str, path, data: bytes) -> RawFile:
    return RawFile(
        source="zenodo",
        entity_type="file",
        source_pk=source_pk,
        url=f"https://zenodo.test/{source_pk}",
        content_hash=hashlib.sha256(data).hexdigest(),
        path=str(path),
        size_bytes=len(data),
    )


def test_verdict_matches_the_file_against_the_row(tmp_path):
    good = tmp_path / "good.csv"
    good.write_bytes(DATA)
    digest = hashlib.sha256(DATA).hexdigest()
    stub = tmp_path / "stub.xlsx"
    stub.write_bytes(STUB)
    # The stub's row carries its own hash and size: only the text tells it apart.
    assert verdict(stub, hashlib.sha256(STUB).hexdigest(), len(STUB)) == "lfs_pointer"
    assert verdict(tmp_path / "nowhere.csv", digest, len(DATA)) == "missing"
    assert verdict(good, digest, len(DATA) + 1) == "size_mismatch"
    assert verdict(good, "0" * 64, len(DATA)) == "hash_mismatch"
    assert verdict(good, digest, len(DATA)) == "ok"


@requires_db
async def test_repair_deletes_bad_files_and_their_rows(db, tmp_path):
    good = tmp_path / "good.csv"
    good.write_bytes(DATA)
    stub = tmp_path / "stub.xlsx"
    stub.write_bytes(STUB)
    db.add_all(
        [
            _row("keep", good, DATA),
            # Two rows name the stub file.
            _row("stub-a", stub, STUB),
            _row("stub-b", stub, STUB),
            _row("gone", tmp_path / "gone.csv", DATA),
        ]
    )
    await db.commit()

    assert (await landing_audit.audit(db, limit=2))["rows"] == 2
    report = await landing_audit.audit(db)
    assert report["rows"] == 4
    assert report["counts"] == {"ok": 1, "missing": 1, "lfs_pointer": 2, **NO_MISMATCH}
    assert {entry["source_pk"] for entry in report["bad"]} == {"stub-a", "stub-b", "gone"}
    assert stub.exists()  # the report deletes nothing

    repaired = await landing_audit.audit(db, repair=True)
    await db.commit()
    assert len(repaired["bad"]) == 3 and not stub.exists()
    remaining = (await db.execute(select(RawFile.source_pk))).scalars().all()
    assert remaining == ["keep"]
    assert (await landing_audit.audit(db))["bad"] == []


@requires_db
async def test_audit_refuses_a_landing_dir_it_cannot_see(db, tmp_path, monkeypatch):
    """Stored paths resolve against the working directory: from the wrong one
    every file would read as missing, and a repair would delete every row."""
    db.add(_row("keep", tmp_path / "good.csv", DATA))
    await db.commit()
    monkeypatch.setattr(
        landing_audit, "get_settings", lambda: SimpleNamespace(landing_dir=str(tmp_path / "nope"))
    )

    with pytest.raises(RuntimeError, match="run from backend/"):
        await landing_audit.audit(db, repair=True)
    assert (await db.execute(select(RawFile.source_pk))).scalars().all() == ["keep"]


async def test_job_exits_1_only_in_strict_mode(monkeypatch, capsys):
    """The wave runs the plain report, so a bad row never fails the wave;
    --strict is for a run by hand."""

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def commit(self):
            return None

    class FakeEngine:
        async def dispose(self):
            return None

    calls: list[dict] = []
    bad = [
        {
            "verdict": "missing",
            "source": "ror",
            "entity_type": "dump",
            "source_pk": "v1",
            "path": "landing/ror/dump/v1.zip",
        }
    ]

    async def fake_audit(_session, **kwargs):
        calls.append(kwargs)
        counts = dict.fromkeys(landing_audit.VERDICTS, 0) | {"missing": len(bad)}
        return {"rows": 2, "counts": counts, "bad": list(bad)}

    monkeypatch.setattr(landing_audit, "audit", fake_audit)
    monkeypatch.setattr(audit_landing, "create_async_engine", lambda _url: FakeEngine())
    monkeypatch.setattr(
        audit_landing, "async_sessionmaker", lambda _engine, expire_on_commit=False: FakeSession
    )
    monkeypatch.setattr(audit_landing, "configure_logging", lambda: None)

    assert await audit_landing.main() == 0
    assert await audit_landing.main(strict=True) == 1
    out = capsys.readouterr().out
    assert "missing        ror/dump v1 landing/ror/dump/v1.zip" in out
    assert '"bad": 1' in out
    assert await audit_landing.main(repair=True, strict=True) == 1
    assert calls[-1] == {"repair": True, "limit": None}
    bad.clear()
    assert await audit_landing.main(strict=True) == 0
