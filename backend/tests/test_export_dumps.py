"""jobs/export_dumps.py: dated CC BY-SA 4.0 Parquet dumps with manifest, deletion
log, and KBART emission."""

import hashlib
import json
from datetime import UTC, datetime

import pyarrow.parquet as pq
from bibliocanon.adapters.work.openalex import to_record as openalex_to_record
from bibliocanon.export import SKG_IF_CONTEXT
from bibliocanon.store import Store
from jobs.export_dumps import KBART_COLUMNS, main
from sqlalchemy import delete
from tests.mapper.helpers import oa_work

from conftest import journal_factory, requires_db
from journal_browser.config import get_settings, reset_settings_cache
from journal_browser.models import Deal, HarvestRun, Institution, Journal, Work
from journal_browser.services.mapper import works as mapper_works


async def _seed(db, institution_factory):
    inst = await institution_factory(ror=get_settings().institution_ror)
    other = Institution(name="Other University", code="other", ror="https://ror.org/other")
    db.add(other)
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
    # A second hosted institution: the dump describes the home institution only.
    foreign = work("d", "10.1234/other-institution")
    foreign.institution_id = other.id
    db.add(foreign)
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
    assert "10.1234/other-institution" not in works.column("doi_normalized").to_pylist()
    assert rows["deals"] == deals.num_rows == 1
    # Public fields only: no institution or Pure ids, no harvest stamps.
    assert "in_scimago" not in journals.column_names
    assert "latest_quartile" not in journals.column_names
    assert "institution_id" not in works.column_names
    assert "pure_uuid" not in works.column_names
    assert "needs_curation" not in deals.column_names
    # manifest sha256 matches the file, schema carries the Parquet types.
    works_entry = next(t for t in manifest["tables"] if t["table"] == "works")
    sha = hashlib.sha256((day1 / "works.parquet").read_bytes()).hexdigest()
    assert works_entry["sha256"] == sha
    assert {"name": "doi_normalized", "type": "string"} in works_entry["schema"]
    assert works_entry["source_updated_at"] is not None
    assert (day1 / "LICENSE").read_text().startswith("Creative Commons Attribution-ShareAlike 4.0")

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


@requires_db
async def test_dump_skg_if_absent_and_present(db, institution_factory, tmp_path, monkeypatch):
    await _seed(db, institution_factory)
    landing = tmp_path / "landing"
    monkeypatch.setenv("JB_LANDING_DIR", str(landing))
    reset_settings_cache()
    monkeypatch.setattr(mapper_works, "_store", None)
    try:
        out = tmp_path / "dumps"
        assert await main(["--out", str(out), "--date", "2026-01-03"]) == 0
        day3 = out / "2026-01-03"
        assert not (landing / "mapper" / "canon.sqlite").exists()
        assert not (day3 / "mapper_works.skg-if.json").exists()
        manifest3 = json.loads((day3 / "manifest.json").read_text())
        assert "skg_if" not in manifest3
        # No verification run yet: no discrepancy row leaves the site.
        assert manifest3["discrepancy_records_verified_at"] is None
        assert pq.read_table(day3 / "discrepancy_records.parquet").num_rows == 0

        def row(issn_l: str, status: str) -> dict:
            return {
                "issn_l": issn_l,
                "field": "apc",
                "level": "conflict",
                "chosen": ["doaj"],
                "values": {"doaj": 100, "openalex": 200},
                "dissent": ["openalex"],
                "verification": {"status": status},
            }

        report = landing / "verification" / "discrepancies_verification.json"
        report.parent.mkdir(parents=True)
        report.write_text(
            json.dumps(
                {
                    "summary": {"generated_at": "2026-01-03T12:00:00+00:00", "rows_total": 2},
                    "rows": [row("1111-1111", "confirmed"), row("2222-2222", "mismatched")],
                }
            )
        )

        canon_file = landing / "mapper" / "canon.sqlite"
        canon_file.parent.mkdir(parents=True, exist_ok=True)
        store = Store(canon_file)
        # oa_work() has the test DOI, which must not leave the site.
        real = oa_work(id="W2", doi="10.5555/real", title="A real work")
        store.add_records(
            [openalex_to_record(w, fetched_at=datetime.now(UTC)) for w in (oa_work(), real)]
        )
        store.commit()
        monkeypatch.setattr(mapper_works, "_store", None)

        assert await main(["--out", str(out), "--date", "2026-01-04"]) == 0
        day4 = out / "2026-01-04"
        skg_path = day4 / "mapper_works.skg-if.json"
        assert skg_path.exists()
        doc = json.loads(skg_path.read_text(encoding="utf-8"))
        assert doc["@context"] == SKG_IF_CONTEXT
        assert len(doc["@graph"]) == 1
        assert doc["@graph"][0]["entity_type"] == "product"
        assert "10.5555/real" in doc["@graph"][0]["local_identifier"]
        assert "abstracts" not in doc["@graph"][0]
        manifest4 = json.loads((day4 / "manifest.json").read_text())
        assert manifest4["discrepancy_records_verified_at"] == "2026-01-03T12:00:00+00:00"
        records = pq.read_table(day4 / "discrepancy_records.parquet").to_pylist()
        assert [(r["issn_l"], r["verification"]) for r in records] == [("1111-1111", "confirmed")]
        sha = hashlib.sha256(skg_path.read_bytes()).hexdigest()
        assert manifest4["skg_if"] == {
            "file": "mapper_works.skg-if.json",
            "entities": 1,
            "sha256": sha,
            "context": SKG_IF_CONTEXT,
            "standard": "RDA SKG-IF",
        }
    finally:
        reset_settings_cache()
