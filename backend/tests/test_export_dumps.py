"""jobs/export_dumps.py: dated CC0 Parquet dumps with manifest, deletion
log, and KBART emission."""

import hashlib
import json

import pyarrow.parquet as pq
from jobs.export_dumps import KBART_COLUMNS, main
from sqlalchemy import delete

from conftest import journal_factory, requires_db
from journal_browser.models import Deal, HarvestRun, Journal, Work


async def _seed(db, institution_factory):
    inst = await institution_factory()
    run = HarvestRun(
        source="pure",
        entity_type="works",
        institution_id=inst.id,
        status="completed",
        config_fingerprint="t",
    )
    db.add(run)
    await db.flush()

    def work(uuid: str, doi: str | None) -> Work:
        return Work(
            institution_id=inst.id,
            pure_uuid=uuid,
            doi_normalized=doi,
            title=f"Work {uuid}",
            norm_title=f"work {uuid}",
            year=2024,
            work_type="article",
            journal_issn_l="1111-1111",
            first_seen_run=run.id,
            last_seen_run=run.id,
        )

    db.add_all([work("a", "10.1234/a"), work("b", "10.1234/b"), work("c", None)])
    db.add(journal_factory("1111-1111", title="Journal One"))
    db.add(journal_factory("2222-2222", title="Journal Two", is_oa=True))
    db.add(Deal(esac_id="esac-1", status="current", summary="deal summary"))
    await db.commit()


@requires_db
async def test_dump_manifest_and_deletion_log(db, institution_factory, tmp_path):
    await _seed(db, institution_factory)
    out = tmp_path / "dumps"
    assert await main(["--out", str(out), "--date", "2026-01-01"]) == 0

    day1 = out / "2026-01-01"
    manifest = json.loads((day1 / "manifest.json").read_text())
    rows = {t["table"]: t["rows"] for t in manifest["tables"]}
    journals = pq.read_table(day1 / "journals.parquet")
    works = pq.read_table(day1 / "works.parquet")
    deals = pq.read_table(day1 / "deals.parquet")
    assert rows["journals"] == journals.num_rows == 2
    assert rows["works"] == works.num_rows == 3
    assert rows["deals"] == deals.num_rows == 1
    # Public fields only: no institution or Pure ids, no harvest stamps.
    assert "institution_id" not in works.column_names
    assert "pure_uuid" not in works.column_names
    assert "needs_curation" not in deals.column_names
    # manifest sha256 matches the file, schema carries the Parquet types.
    works_entry = next(t for t in manifest["tables"] if t["table"] == "works")
    sha = hashlib.sha256((day1 / "works.parquet").read_bytes()).hexdigest()
    assert works_entry["sha256"] == sha
    assert {"name": "doi_normalized", "type": "string"} in works_entry["schema"]
    assert works_entry["source_updated_at"] is not None
    assert (day1 / "LICENSE").read_text().startswith("CC0 1.0 Universal")

    kbart_path = next(p for p in day1.iterdir() if p.name.endswith(".txt"))
    lines = kbart_path.read_text(encoding="utf-8").splitlines()
    assert lines[0].split("\t") == list(KBART_COLUMNS)
    assert manifest["kbart"]["rows"] == 2
    assert manifest["kbart"]["file"] == kbart_path.name
    oa_row = next(line for line in lines[1:] if line.startswith("Journal Two\t"))
    assert oa_row.split("\t")[KBART_COLUMNS.index("access_type")] == "F"

    assert json.loads((day1 / "deletions.json").read_text())["previous_dump"] is None

    # Second run after one journal and one work DOI disappear: the deletion
    # log names the removed public keys, not the keyless rows.
    await db.execute(delete(Work).where(Work.doi_normalized == "10.1234/b"))
    await db.execute(delete(Journal).where(Journal.issn_l == "2222-2222"))
    await db.commit()
    assert await main(["--out", str(out), "--date", "2026-01-02"]) == 0

    deletions = json.loads((out / "2026-01-02" / "deletions.json").read_text())
    assert deletions["previous_dump"] == "2026-01-01"
    assert deletions["journals"]["removed"] == ["2222-2222"]
    assert deletions["works"]["removed"] == ["10.1234/b"]
    day2 = json.loads((out / "2026-01-02" / "manifest.json").read_text())
    assert {t["table"]: t["rows"] for t in day2["tables"]}["works"] == 2


def test_kbart_columns_are_the_rp9_2026_order():
    assert KBART_COLUMNS[:5] == (
        "publication_title",
        "alternate_publication_title",
        "alternate_title_type",
        "print_identifier",
        "online_identifier",
    )
    assert KBART_COLUMNS[-2:] == ("access_type", "ojb_issns")
