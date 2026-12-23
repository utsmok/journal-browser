"""jobs/publish_dumps_zenodo.py: each dump becomes the next version of one
Zenodo record, carrying only the new dump's files."""

import json
from types import SimpleNamespace
from typing import cast

import pytest
from bibliofabric.zenodo import ZenodoClient
from jobs.publish_dumps_zenodo import metadata, publish


def client(deps: "FakeDepositions") -> ZenodoClient:
    return cast(ZenodoClient, SimpleNamespace(depositions=deps))


class FakeDepositions:
    def __init__(self, carried: list[str], fail_on: str | None = None):
        self.carried = carried
        self.fail_on = fail_on
        self.calls: list[tuple] = []

    def _draft(self, files: list[str]):
        return SimpleNamespace(
            id=2,
            files=[SimpleNamespace(id=f"f-{n}") for n in files],
            links={"html": "https://zenodo.org/deposit/2"},
        )

    async def create(self):
        self.calls.append(("create",))
        return self._draft([])

    async def new_version(self, deposition_id):
        self.calls.append(("new_version", deposition_id))
        return self._draft(self.carried)

    async def delete_file(self, deposition_id, file_id):
        self.calls.append(("delete_file", file_id))

    async def upload_file(self, deposition_id, path):
        if path.name == self.fail_on:
            raise RuntimeError("upload failed")
        self.calls.append(("upload", path.name))

    async def update(self, deposition_id, metadata):
        self.calls.append(("update", metadata["version"], metadata["license"]))

    async def publish(self, deposition_id):
        self.calls.append(("publish",))
        return SimpleNamespace(id=2, doi="10.5281/zenodo.2", conceptdoi="10.5281/zenodo.1")

    async def delete(self, deposition_id):
        self.calls.append(("delete", deposition_id))


@pytest.fixture
def dump(tmp_path):
    day = tmp_path / "2026-02-01"
    day.mkdir()
    manifest = {
        "tables": [
            {"table": t, "rows": 1}
            for t in ("journals", "works", "deals", "discrepancy_stats", "discrepancy_records")
        ],
        "kbart": {"file": "kbart.txt"},
    }
    (day / "manifest.json").write_text(json.dumps(manifest))
    (day / "journals.parquet").write_bytes(b"x")
    return day


async def test_new_version_replaces_the_carried_files(dump):
    deps = FakeDepositions(carried=["old_kbart", "old_journals"])
    entry = await publish(client(deps), dump, {"deposition_id": 1}, draft_only=False)
    assert entry == {"id": 2, "doi": "10.5281/zenodo.2", "concept_doi": "10.5281/zenodo.1"}
    assert deps.calls == [
        ("new_version", 1),
        ("delete_file", "f-old_kbart"),
        ("delete_file", "f-old_journals"),
        ("upload", "journals.parquet"),
        ("upload", "manifest.json"),
        ("update", "2026-02-01", "cc-by-sa-4.0"),
        ("publish",),
    ]


def test_description_lists_the_mapper_file_only_when_the_dump_has_it(dump):
    manifest = json.loads((dump / "manifest.json").read_text())
    assert "literature mapper" not in metadata(dump.name, manifest)["description"]
    manifest["skg_if"] = {"file": "mapper_works.skg-if.json", "entities": 1234}
    description = metadata(dump.name, manifest)["description"]
    assert "<code>mapper_works.skg-if.json</code>: 1,234 publications" in description


async def test_draft_only_stops_before_publishing(dump):
    deps = FakeDepositions(carried=[])
    entry = await publish(client(deps), dump, {}, draft_only=True)
    assert entry is None
    assert deps.calls[0] == ("create",)
    assert ("publish",) not in deps.calls
    assert not any(c[0] == "delete" for c in deps.calls)


async def test_failed_upload_deletes_the_draft(dump):
    deps = FakeDepositions(carried=[], fail_on="manifest.json")
    with pytest.raises(RuntimeError):
        await publish(client(deps), dump, {"deposition_id": 1}, draft_only=False)
    assert deps.calls[-1] == ("delete", 2)
    assert ("publish",) not in deps.calls
