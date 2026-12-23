"""Round-trip and idempotency tests for jobs/curation_bundle.py."""

import gzip
import importlib.util
import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import delete, func, select, text

from conftest import requires_db
from journal_browser.config import get_settings, load_settings_yaml, reset_settings_cache
from journal_browser.models import (
    AuthorIdentity,
    Deal,
    DealInstitution,
    DealJournal,
    DocEdit,
    HarvestRun,
    Institution,
    ManualOverride,
    MapperProject,
    MapperProjectEvent,
    MapperProjectPaper,
    MapperWork,
    Publisher,
    StatusChangeLog,
    Work,
    WorkIdentity,
)

_SPEC = importlib.util.spec_from_file_location(
    "curation_bundle_mod",
    Path(__file__).resolve().parents[1] / "jobs" / "curation_bundle.py",
)
assert _SPEC is not None and _SPEC.loader is not None
curation_bundle = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(curation_bundle)


@requires_db
async def test_curation_bundle_roundtrip_and_idempotent_reimport(
    db, db_engine, tmp_path, monkeypatch
):
    settings_path = tmp_path / "settings.yaml"
    bundle_path = tmp_path / "bundle.json"
    monkeypatch.setenv("JB_SETTINGS_YAML", str(settings_path))
    settings_path.write_text("ignored_issns:\n- 1234-5678\n- 9876-543X\n", encoding="utf-8")
    reset_settings_cache()

    try:
        # Institutions created in (ut, rug) order before export.
        ut = Institution(code="ut", name="University of Twente", active=True)
        rug = Institution(code="rug", name="University of Groningen", active=True)
        db.add_all([ut, rug])
        await db.flush()

        pub_els = Publisher(name="Elsevier", openaccess_nl_slug="elsevier")
        pub_manual = Publisher(name="Manual Press")
        db.add_all([pub_els, pub_manual])
        await db.flush()

        # 1. Harvested deal with manual overrides, caps, excluded journal, and scoped journal.
        curated_deal = Deal(
            publisher_id=pub_els.id,
            esac_id="els2025",
            consortium="UKB",
            status="current",
            start_year=2025,
            end_year=2027,
            cap_text="100 articles/year",
            cap_numbers={"2025": 100, "2026": 110},
            cap_usage=[{"year": 2025, "used": 42}],
            jct_data_url="https://jct.test/els2025",
            summary="Curated summary",
            needs_curation=False,
            curation_resolved_reason="checked",
            last_reviewed=date(2026, 11, 20),
        )
        # 2. Purely manual deal without esac_id.
        manual_deal = Deal(
            publisher_id=pub_manual.id,
            esac_id=None,
            consortium="Local",
            status="current",
            start_year=2025,
            end_year=2026,
            cap_numbers={"2025": 25},
        )
        # 3. Uncurated harvested deal (must stay out of the bundle).
        raw_deal = Deal(
            publisher_id=pub_els.id,
            esac_id="raw2025",
            status="current",
            jct_data_url="https://jct.test/raw2025",
        )
        db.add_all([curated_deal, manual_deal, raw_deal])
        await db.flush()

        db.add_all(
            [
                DealJournal(
                    deal_id=curated_deal.id,
                    issn="1111-1111",
                    issn_l="1111-1111",
                    journal_name="JCT Kept",
                    source="jct",
                    excluded=False,
                ),
                DealJournal(
                    deal_id=curated_deal.id,
                    issn="2222-2222",
                    issn_l="2222-2222",
                    journal_name="JCT Excluded",
                    source="jct",
                    excluded=True,
                ),
                DealJournal(
                    deal_id=curated_deal.id,
                    issn="3333-3333",
                    issn_l="3333-3333",
                    journal_name="Manual Addition",
                    source="manual",
                    excluded=False,
                ),
                DealJournal(
                    deal_id=curated_deal.id,
                    institution_id=ut.id,
                    issn="4444-4444",
                    issn_l="4444-4444",
                    journal_name="UT Scoped",
                    source="manual",
                    excluded=False,
                ),
                DealJournal(
                    deal_id=manual_deal.id,
                    issn="5555-5555",
                    issn_l="5555-5555",
                    journal_name="Manual Deal Journal",
                    source="manual",
                    excluded=False,
                ),
                DealInstitution(
                    deal_id=curated_deal.id,
                    institution_id=ut.id,
                    participation="named",
                    participation_note="verified",
                    journal_override=True,
                ),
                ManualOverride(
                    table_name="deals",
                    row_key=str(curated_deal.id),
                    field="summary",
                    value="Curated summary",
                    rationale="librarian edit",
                    set_by="admin",
                ),
                ManualOverride(
                    table_name="deals",
                    row_key=str(curated_deal.id),
                    field="publisher_id",
                    value=pub_els.id,
                ),
                ManualOverride(
                    table_name="deal_institutions",
                    row_key=f"{curated_deal.id}:{rug.id}",
                    field="removed",
                    value=True,
                ),
            ]
        )

        # Author identities: confirmed + rejected exported; plain candidate excluded.
        db.add_all(
            [
                AuthorIdentity(
                    institution_id=ut.id,
                    author_pure_uuid="auth-1",
                    source="openalex",
                    external_id="A100",
                    status="confirmed",
                    method="admin",
                    confidence=1.0,
                    n_works=5,
                    orcid_corroborated=True,
                    evidence={"note": "checked"},
                ),
                AuthorIdentity(
                    institution_id=ut.id,
                    author_pure_uuid="auth-2",
                    source="openalex",
                    external_id="A200",
                    status="rejected",
                    method="trgm",
                    confidence=0.8,
                    n_works=1,
                ),
                AuthorIdentity(
                    institution_id=ut.id,
                    author_pure_uuid="auth-3",
                    source="openalex",
                    external_id="A300",
                    status="candidate",
                    method="trgm",
                    confidence=0.7,
                ),
            ]
        )

        # Works + WorkIdentities.
        run = HarvestRun(
            source="pure",
            entity_type="work",
            config_fingerprint="test",
            status="completed",
        )
        db.add(run)
        await db.flush()
        works = [
            Work(
                institution_id=ut.id,
                pure_uuid=f"work-{n}",
                title=f"Work {n}",
                norm_title=f"work {n}",
                year=2025,
                first_seen_run=run.id,
                last_seen_run=run.id,
            )
            for n in range(1, 5)
        ]
        db.add_all(works)
        await db.flush()

        db.add_all(
            [
                # Curated fuzzy match (confirmed) -> exported.
                WorkIdentity(
                    institution_id=ut.id,
                    source="openalex",
                    source_pk="W1",
                    work_id="work-1",
                    matched_by="trgm:0.95",
                    confidence=0.96,
                    status="confirmed",
                    note="bulk confirmed",
                ),
                # Curated fuzzy rejection (missing) -> exported.
                WorkIdentity(
                    institution_id=ut.id,
                    source="openalex",
                    source_pk="W2",
                    work_id="work-2",
                    matched_by="trgm:0.85",
                    confidence=0.85,
                    status="missing",
                    note="rejected candidate",
                ),
                # Unedited DOI match -> excluded.
                WorkIdentity(
                    institution_id=ut.id,
                    source="openalex",
                    source_pk="doi:10.1/auto",
                    work_id="work-3",
                    matched_by="doi",
                    confidence=1.0,
                    status="confirmed",
                ),
                # Admin-flipped DOI match -> exported via StatusChangeLog.
                WorkIdentity(
                    institution_id=ut.id,
                    source="openalex",
                    source_pk="doi:10.1/flipped",
                    work_id="work-4",
                    matched_by="doi",
                    confidence=1.0,
                    status="missing",
                    note="wrong DOI link",
                ),
                StatusChangeLog(
                    table_name="work_identity",
                    row_key={
                        "institution_id": ut.id,
                        "source": "openalex",
                        "source_pk": "doi:10.1/flipped",
                    },
                    old_value="confirmed",
                    new_value="missing",
                    changed_by="reviewer",
                ),
            ]
        )

        # DocEdit.
        db.add(
            DocEdit(
                doc_slug="jisc-opf",
                block_key="b1",
                original_hash="orig-sha",
                replacement="Updated docs paragraph.",
                updated_at=datetime(2026, 11, 25, tzinfo=UTC),
            )
        )
        await db.commit()

        # Export via CLI entrypoint coroutine.
        await curation_bundle._run_export(bundle_path)
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        assert bundle["format_version"] == 1
        assert {d["esac_id"] for d in bundle["deals"]} == {"els2025", None}
        assert bundle["ignored_issns"] == ["1234-5678", "9876-543X"]
        assert len(bundle["author_identities"]) == 2
        assert {w["source_pk"] for w in bundle["work_identities"]} == {
            "W1",
            "W2",
            "doi:10.1/flipped",
        }
        assert len(bundle["doc_edits"]) == 1

        # Wipe database and recreate institutions in REVERSE order so IDs shift!
        await db.execute(
            text(
                "TRUNCATE deals, publishers, manual_overrides, author_identities, "
                "work_identity, works, harvest_runs, institutions, doc_edits, status_changes "
                "RESTART IDENTITY CASCADE"
            )
        )
        await db.commit()
        db.expunge_all()

        # Reverse order: rug gets id=1, ut gets id=2; create dummy publisher so id shifts too.
        new_rug = Institution(code="rug", name="University of Groningen", active=True)
        new_ut = Institution(code="ut", name="University of Twente", active=True)
        dummy_pub = Publisher(name="Unrelated Publisher")
        db.add_all([new_rug, new_ut, dummy_pub])
        await db.flush()
        new_ut_id = new_ut.id
        new_rug_id = new_rug.id
        assert new_ut_id == 2 and new_rug_id == 1

        new_run = HarvestRun(
            source="pure",
            entity_type="work",
            config_fingerprint="test-2",
            status="completed",
        )
        db.add(new_run)
        await db.flush()
        db.add_all(
            [
                Work(
                    institution_id=new_ut.id,
                    pure_uuid=f"work-{n}",
                    title=f"Work {n}",
                    norm_title=f"work {n}",
                    year=2025,
                    first_seen_run=new_run.id,
                    last_seen_run=new_run.id,
                )
                for n in range(1, 5)
            ]
        )
        await db.commit()

        # Pre-seed an existing ignored ISSN in settings.yaml to verify idempotent merge.
        settings_path.write_text("ignored_issns:\n- 0000-0001\n", encoding="utf-8")
        reset_settings_cache()

        # Import twice via CLI entrypoint coroutine to verify restoration and idempotency.
        await curation_bundle._run_import(bundle_path)
        await curation_bundle._run_import(bundle_path)

        db.expire_all()
        deals = (await db.scalars(select(Deal).order_by(Deal.id))).all()
        assert len(deals) == 2
        restored_curated = next(d for d in deals if d.esac_id == "els2025")
        restored_manual = next(d for d in deals if d.esac_id is None)
        assert restored_curated.cap_numbers == {"2025": 100, "2026": 110}
        assert restored_curated.cap_usage == [{"year": 2025, "used": 42}]
        assert restored_curated.curation_resolved_reason == "checked"
        assert restored_curated.last_reviewed == date(2026, 11, 20)
        assert restored_manual.cap_numbers == {"2025": 25}

        djs = (
            await db.scalars(select(DealJournal).where(DealJournal.deal_id == restored_curated.id))
        ).all()
        by_issn = {dj.issn: dj for dj in djs}
        # Only curated DealJournals (excluded=True, manual, scoped) were exported
        # for the harvested deal.
        assert set(by_issn) == {"2222-2222", "3333-3333", "4444-4444"}
        assert by_issn["2222-2222"].excluded is True
        assert by_issn["3333-3333"].source == "manual"
        assert by_issn["4444-4444"].institution_id == new_ut_id

        manual_djs = (
            await db.scalars(select(DealJournal).where(DealJournal.deal_id == restored_manual.id))
        ).all()
        assert [dj.issn for dj in manual_djs] == ["5555-5555"]

        dis = (
            await db.scalars(
                select(DealInstitution).where(DealInstitution.deal_id == restored_curated.id)
            )
        ).all()
        assert len(dis) == 1
        assert dis[0].institution_id == new_ut_id
        assert dis[0].journal_override is True
        assert dis[0].participation_note == "verified"

        ovs = (await db.scalars(select(ManualOverride))).all()
        assert len(ovs) == 3
        by_ov = {(ov.table_name, ov.field): ov for ov in ovs}
        assert by_ov[("deals", "summary")].row_key == str(restored_curated.id)
        assert by_ov[("deals", "publisher_id")].value == restored_curated.publisher_id
        assert (
            by_ov[("deal_institutions", "removed")].row_key == f"{restored_curated.id}:{new_rug_id}"
        )

        # Re-import created no duplicates.
        assert await db.scalar(select(func.count()).select_from(AuthorIdentity)) == 2
        assert await db.scalar(select(func.count()).select_from(WorkIdentity)) == 3
        assert await db.scalar(select(func.count()).select_from(DocEdit)) == 1
        doc_edit = await db.scalar(select(DocEdit))
        assert doc_edit is not None and doc_edit.replacement == "Updated docs paragraph."

        assert load_settings_yaml()["ignored_issns"] == ["0000-0001", "1234-5678", "9876-543X"]
        assert get_settings().ignored_issns == ["0000-0001", "1234-5678", "9876-543X"]
    finally:
        reset_settings_cache()


@requires_db
async def test_import_skips_missing_work_and_unknown_institution_cleanly(
    db, institution_factory, tmp_path, monkeypatch
):
    monkeypatch.setenv("JB_SETTINGS_YAML", str(tmp_path / "settings.yaml"))
    reset_settings_cache()
    try:
        await institution_factory(code="ut")
        await db.commit()
        bundle = {
            "format_version": 1,
            "deals": [],
            "manual_overrides": [],
            "ignored_issns": [],
            "author_identities": [
                {
                    "institution_code": "unknown",
                    "author_pure_uuid": "a1",
                    "source": "openalex",
                    "external_id": "A1",
                    "status": "confirmed",
                }
            ],
            "work_identities": [
                {
                    "institution_code": "ut",
                    "source": "openalex",
                    "source_pk": "W999",
                    "work_id": "missing-work-uuid",
                    "matched_by": "trgm:0.95",
                    "status": "confirmed",
                }
            ],
            "doc_edits": [],
        }
        summary = await curation_bundle.import_bundle(db, bundle)
        assert summary["skipped_author_identities"] == 1
        assert summary["skipped_work_identities_missing_work"] == 1
    finally:
        reset_settings_cache()


@requires_db
async def test_harvested_deal_keeps_its_terms_and_reviewed_date_is_not_curation(
    db, institution_factory, tmp_path, monkeypatch
):
    """JCT fills last_reviewed on every harvested deal, so it must not pull
    the deal into the bundle; and an import restores only the curation state
    of a harvested deal that already exists, never its harvested terms."""
    monkeypatch.setenv("JB_SETTINGS_YAML", str(tmp_path / "settings.yaml"))
    reset_settings_cache()
    try:
        await institution_factory(code="ut")
        reviewed_only = Deal(esac_id="jct2025", status="current", last_reviewed=date(2026, 1, 5))
        live = Deal(esac_id="els2025", status="current", summary="Fresh harvested terms")
        db.add_all([reviewed_only, live])
        await db.commit()
        assert (await curation_bundle.export_bundle(db))["deals"] == []

        entry = {
            "ref": "esac:els2025",
            "esac_id": "els2025",
            "publisher": None,
            "status": "expired",
            "summary": "Old exported terms",
            "cap_usage": [{"year": 2025, "used": 42}],
            "needs_curation": False,
            "curation_resolved_reason": "checked",
            "provenance": [{"source": "owner_curation", "note": "cap confirmed"}],
        }
        bundle = {"format_version": 1, "deals": [entry], "manual_overrides": []}
        await curation_bundle.import_bundle(db, bundle)
        await db.refresh(live)
        assert (live.status, live.summary) == ("current", "Fresh harvested terms")
        assert live.cap_usage == [{"year": 2025, "used": 42}]
        assert live.curation_resolved_reason == "checked"
        assert live.provenance == [{"source": "owner_curation", "note": "cap confirmed"}]
    finally:
        reset_settings_cache()


@requires_db
async def test_curation_bundle_cli_subprocess(db, institution_factory, tmp_path):
    await institution_factory(code="ut")
    db.add(
        DocEdit(
            doc_slug="overview",
            block_key="b0",
            original_hash="h0",
            replacement="CLI roundtrip text.",
        )
    )
    await db.commit()

    bundle_path = tmp_path / "cli_bundle.json"
    backend_root = Path(__file__).resolve().parents[1]
    env = {
        **os.environ,
        "JB_SETTINGS_YAML": str(tmp_path / "settings.yaml"),
    }
    exp = subprocess.run(
        [sys.executable, "jobs/curation_bundle.py", "export", "--out", str(bundle_path)],
        cwd=backend_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert exp.returncode == 0, exp.stderr
    imp = subprocess.run(
        [sys.executable, "jobs/curation_bundle.py", "import", "--in", str(bundle_path)],
        cwd=backend_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert imp.returncode == 0, imp.stderr
    assert json.loads(imp.stdout)["doc_edits"] == 1


@requires_db
async def test_mapper_projects_survive_a_restore_into_other_work_ids(db, tmp_path, monkeypatch):
    monkeypatch.setenv("JB_SETTINGS_YAML", str(tmp_path / "settings.yaml"))
    reset_settings_cache()
    works = [
        MapperWork(canonical_id=f"doi:10.5555/{n}", doi=f"10.5555/{n}", title=f"Work {n}")
        for n in ("seed", "found")
    ]
    db.add_all(works)
    project = MapperProject(id="p1", name="Oxygenators", brief="My question")
    db.add(project)
    await db.flush()
    seed, found = (w.id for w in works)
    db.add_all(
        [
            MapperProjectPaper(project_id="p1", work_id=seed, state="core", note="start here"),
            MapperProjectPaper(
                project_id="p1",
                work_id=found,
                state="excluded",
                provenance=[{"via": "expansion", "from_work_id": seed}],
            ),
            MapperProjectEvent(
                project_id="p1", kind="state", payload={"work_ids": [seed], "state": "core"}
            ),
        ]
    )
    await db.commit()
    bundle = json.loads(json.dumps(await curation_bundle.export_bundle(db)))

    # The new database already knows one of the works, under another id.
    await db.execute(delete(MapperProject))
    await db.execute(delete(MapperWork))
    db.add(MapperWork(canonical_id="W9", doi="10.5555/found", title="Newer title"))
    await db.commit()
    db.expunge_all()

    for _ in range(2):  # the second import changes nothing
        await curation_bundle.import_bundle(db, bundle)
        restored = await db.get(MapperProject, "p1")
        assert (restored.name, restored.brief) == ("Oxygenators", "My question")
        ids = dict((await db.execute(select(MapperWork.doi, MapperWork.id))).all())
        assert len(ids) == 2
        assert ids["10.5555/seed"] != seed
        papers = {p.work_id: p for p in await db.scalars(select(MapperProjectPaper))}
        assert papers[ids["10.5555/seed"]].note == "start here"
        excluded = papers[ids["10.5555/found"]]
        assert excluded.state == "excluded"
        assert excluded.provenance[0]["from_work_id"] == ids["10.5555/seed"]
        events = (await db.scalars(select(MapperProjectEvent))).all()
        assert [e.payload["work_ids"] for e in events] == [[ids["10.5555/seed"]]]
        db.expunge_all()

    # A bundle written before the mapper was covered still imports.
    del bundle["mapper_projects"], bundle["mapper_works"]
    assert (await curation_bundle.import_bundle(db, bundle))["mapper_projects"] == 0


@requires_db
async def test_nightly_export_script_writes_private_files_and_keeps_30(db, tmp_path):
    db.add(DocEdit(doc_slug="a", block_key="b0", original_hash="h", replacement="text"))
    await db.commit()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "uv").write_text(f'#!/bin/sh\nshift 3\nexec "{sys.executable}" "$@"\n')
    (bin_dir / "uv").chmod(0o755)
    target = tmp_path / "backups" / "curation"
    target.mkdir(parents=True)
    for n in range(31):
        old = target / f"curation-20260101-0000{n:02}.json.gz"
        old.write_bytes(b"")
        os.utime(old, (n, n))
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "JB_BACKUP_DIR": str(tmp_path / "backups"),
        "JB_SETTINGS_YAML": str(tmp_path / "settings.yaml"),
    }
    env.pop("JB_ALERT_WEBHOOK_URL", None)
    script = Path(__file__).resolve().parents[1] / "scripts" / "curation_export.sh"
    done = subprocess.run(["sh", script], env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr

    files = sorted(target.iterdir(), key=lambda p: p.stat().st_mtime)
    assert len(files) == 30
    assert files[-1].stat().st_mode & 0o777 == 0o600
    with gzip.open(files[-1], "rt") as fh:
        assert json.load(fh)["doc_edits"][0]["replacement"] == "text"

    env["JB_DATABASE_URL"] = "postgresql+asyncpg://nobody:x@127.0.0.1:1/none"
    failed = subprocess.run(["sh", script], env=env, capture_output=True, text=True, check=False)
    assert failed.returncode == 1 and "curation export failed" in failed.stdout
    assert sorted(target.iterdir(), key=lambda p: p.stat().st_mtime) == files
