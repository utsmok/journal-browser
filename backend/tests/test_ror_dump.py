"""The monthly ROR dump refresh (refresh_ror_dump): idempotent per
release, records the zip in raw_files, and the second run does nothing."""

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from sqlalchemy import select

from conftest import requires_db
from journal_browser.config import reset_settings_cache
from journal_browser.harvest import ror
from journal_browser.models import PartnerInstitution, RawFile


class _FakeDumps:
    """Answers dumps.latest() and writes a small dump zip on download."""

    downloads = 0

    def __init__(self, records: list[dict[str, Any]]):
        self.records = records

    async def latest(self):
        return SimpleNamespace(
            version="v9.9",
            record_id=424242,
            title="ROR Data",
            zip_url="https://zenodo.test/ror-data-v9.9.zip",
        )

    async def download(self, dump, dest) -> Path:
        _FakeDumps.downloads += 1
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(dest, "w") as archive:
            archive.writestr("v9.9-ror-data.json", json.dumps(self.records))
            archive.writestr("v9.9-ror-data.csv", "id\n")
        return dest


class _FakeRorClient:
    records: ClassVar[list[dict[str, Any]]] = []

    def __init__(self, settings=None, *, mailto=None, **_kw):
        self.dumps = _FakeDumps(_FakeRorClient.records)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _landing(tmp_path, monkeypatch):
    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    reset_settings_cache()
    yield tmp_path
    reset_settings_cache()


_RECORDS = [
    {
        "id": "https://ror.org/05f000001",
        "names": [{"types": ["ror_display"], "value": "Dumpy University"}],
        "types": ["education"],
        "status": "active",
    }
]


@requires_db
async def test_dump_refresh_is_idempotent_per_release(db, monkeypatch, _landing):
    db.add_all(
        [
            PartnerInstitution(ror="05f000001", name="Stub", openalex_id="I1"),
            PartnerInstitution(ror="05f000002", name="Not in dump"),
        ]
    )
    await db.commit()

    _FakeRorClient.records = _RECORDS
    _FakeDumps.downloads = 0
    monkeypatch.setattr(ror, "RorClient", _FakeRorClient)

    stats = await ror.refresh_ror_dump(db)

    # First run: downloads once, loads the partner the dump holds, records
    # the release in raw_files.
    assert _FakeDumps.downloads == 1
    assert stats is not None and stats["loaded"] == 1
    row = await db.scalar(
        select(RawFile).where(RawFile.source == "ror", RawFile.entity_type == "dump")
    )
    assert row is not None and row.source_pk == "v9.9"
    assert row.url == "https://zenodo.test/ror-data-v9.9.zip"
    landing = _landing / "ror" / "dump"
    assert [p.name for p in landing.iterdir()] == ["v9.9.zip"]

    db.expire_all()
    partner = await db.scalar(
        select(PartnerInstitution).where(PartnerInstitution.ror == "05f000001")
    )
    assert partner is not None and partner.name == "Dumpy University"

    # Second run for the same release: no download, no load, None result.
    stats2 = await ror.refresh_ror_dump(db)
    assert stats2 is None
    assert _FakeDumps.downloads == 1

    # A recorded release whose landing file vanished downloads and loads again.
    (landing / "v9.9.zip").unlink()
    stats3 = await ror.refresh_ror_dump(db)
    assert stats3 is not None and stats3["loaded"] == 1
    assert _FakeDumps.downloads == 2
