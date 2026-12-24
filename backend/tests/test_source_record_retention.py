"""source_records retention: superseded-version selection, the prune pass,
and the in-place removal of dropped payload keys."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select

from conftest import requires_db
from journal_browser.harvest.pure.entities import latest_publication_records
from journal_browser.ingest import content_hash, store_versions
from journal_browser.models import ApcEvidence, Author, HarvestRun, SourceRecord, Work
from journal_browser.retention import (
    delete_versions,
    prune_superseded,
    strip_stored_payloads,
    superseded_versions,
)

NOW = datetime(2026, 11, 25, tzinfo=UTC)
PURE_PK = "oai:ris.utwente.nl:publications/11111111-1111-1111-1111-111111111111"


async def _version(
    db,
    source: str,
    entity_type: str,
    pk: str,
    payload: dict[str, Any],
    *,
    age_days: int,
    institution_id: int | None = None,
) -> SourceRecord:
    run = HarvestRun(
        source=source,
        entity_type=entity_type,
        institution_id=institution_id,
        status="completed",
        config_fingerprint=f"{source}-{entity_type}-{institution_id}-{age_days}",
        stats={},
    )
    db.add(run)
    await db.flush()
    row = SourceRecord(
        source=source,
        entity_type=entity_type,
        source_pk=pk,
        payload=payload,
        content_hash=content_hash(payload),
        harvest_run_id=run.id,
        harvested_at=NOW - timedelta(days=age_days),
    )
    db.add(row)
    await db.flush()
    return row


def _ids(rows: list[tuple[int, str, str, int]]) -> list[int]:
    return sorted(row[0] for row in rows)


async def _selected(db, **kwargs) -> list[tuple[int, str, str, int]]:
    return await superseded_versions(db, after_id=0, batch=10_000, **kwargs)


async def _stored_ids(db) -> list[int]:
    return list((await db.scalars(select(SourceRecord.id).order_by(SourceRecord.id))).all())


# ── Selection ──────────────────────────────────────────────────────────────


@requires_db
async def test_older_versions_are_superseded_inside_their_institution(db, institution_factory):
    ut = await institution_factory(code="ut")
    rug = await institution_factory(code="rug")
    ut_old = await _version(
        db, "openalex", "works_stats", "W1", {"v": 1}, age_days=30, institution_id=ut.id
    )
    await _version(db, "openalex", "works_stats", "W1", {"v": 2}, age_days=10, institution_id=ut.id)
    # RUG's only version is older than UT's newest one, but it is the newest
    # version RUG's readers see.
    await _version(
        db, "openalex", "works_stats", "W1", {"v": 3}, age_days=20, institution_id=rug.id
    )
    global_old = await _version(db, "openaire", "facts", "F1", {"v": 1}, age_days=30)
    await _version(db, "openaire", "facts", "F1", {"v": 2}, age_days=10)
    await _version(db, "crossref", "work", "C1", {"v": 1}, age_days=40)
    await db.commit()

    rows = await _selected(db)

    assert _ids(rows) == sorted([ut_old.id, global_old.id])
    assert [(row[1], row[2]) for row in rows] == [
        ("openalex", "works_stats"),
        ("openaire", "facts"),
    ]
    assert all(row[3] > 0 for row in rows)


@requires_db
async def test_equal_timestamps_resolve_by_id(db):
    older = await _version(db, "crossref", "work", "C1", {"v": 1}, age_days=5)
    await _version(db, "crossref", "work", "C1", {"v": 2}, age_days=5)
    await db.commit()

    assert _ids(await _selected(db)) == [older.id]


@requires_db
async def test_version_referenced_by_apc_evidence_stays(db):
    old = await _version(db, "openapc", "article", "10.1/x", {"euro": 1}, age_days=30)
    await _version(db, "openapc", "article", "10.1/x", {"euro": 2}, age_days=5)
    db.add(ApcEvidence(doi="10.1/x", euro=1, source_record_id=old.id))
    await db.commit()

    assert await _selected(db) == []
    assert await delete_versions(db, [old.id]) == 0


@requires_db
async def test_keep_min_age_and_source_narrow_the_selection(db):
    v1 = await _version(db, "crossref", "work", "C1", {"v": 1}, age_days=30)
    v2 = await _version(db, "crossref", "work", "C1", {"v": 2}, age_days=20)
    v3 = await _version(db, "crossref", "work", "C1", {"v": 3}, age_days=10)
    await _version(db, "crossref", "work", "C1", {"v": 4}, age_days=1)
    await db.commit()

    assert _ids(await _selected(db)) == [v1.id, v2.id, v3.id]
    assert _ids(await _selected(db, keep=2)) == [v1.id, v2.id]
    assert _ids(await _selected(db, older_than=NOW - timedelta(days=5))) == [v1.id, v2.id, v3.id]
    assert await _selected(db, source="openalex") == []


# ── Prune pass ─────────────────────────────────────────────────────────────


@requires_db
async def test_dry_run_reports_without_deleting(db):
    old_id = (await _version(db, "crossref", "work", "C1", {"v": 1}, age_days=30)).id
    await _version(db, "crossref", "work", "C1", {"v": 2}, age_days=5)
    await db.commit()

    report = await prune_superseded(db)

    assert report["mode"] == "dry-run"
    assert report["rows"] == 1 and report["deleted"] == 0
    assert old_id in await _stored_ids(db)


@requires_db
async def test_apply_deletes_the_selection_once_and_reports_bytes(db):
    await _version(db, "crossref", "work", "C1", {"v": 1}, age_days=30)
    new = await _version(db, "crossref", "work", "C1", {"v": 2}, age_days=5)
    single = await _version(db, "crossref", "work", "C2", {"v": 1}, age_days=30)
    await _version(db, "openaire", "facts", "F1", {"v": 1}, age_days=30)
    facts_new = await _version(db, "openaire", "facts", "F1", {"v": 2}, age_days=5)
    await db.commit()

    # The pass rolls the session back, which expires these instances.
    kept = sorted([new.id, single.id, facts_new.id])
    # One id per committed range: every range is scanned whatever its size.
    report = await prune_superseded(db, apply=True, batch=1)

    assert await _stored_ids(db) == kept
    assert report["mode"] == "apply"
    assert report["rows"] == report["deleted"] == 2
    assert (
        report["payload_bytes"]
        == sum(group["payload_bytes"] for group in report["by_source"].values())
        > 0
    )
    assert {name: group["rows"] for name, group in report["by_source"].items()} == {
        "crossref/work": 1,
        "openaire/facts": 1,
    }
    assert (await prune_superseded(db, apply=True))["rows"] == 0


@requires_db
async def test_institution_scoped_reader_sees_the_same_records_after_prune(db, institution_factory):
    ut = await institution_factory(code="ut")
    rug = await institution_factory(code="rug")
    await _version(
        db, "pure", "work_cerif", PURE_PK, {"title": "old"}, age_days=40, institution_id=ut.id
    )
    await _version(
        db, "pure", "work_cerif", PURE_PK, {"title": "UT"}, age_days=10, institution_id=ut.id
    )
    await _version(
        db, "pure", "work_cerif", PURE_PK, {"title": "RUG"}, age_days=20, institution_id=rug.id
    )
    await db.commit()
    # The pass rolls the session back, which expires these instances.
    inst_ids = [ut.id, rug.id]
    before = {inst_id: await latest_publication_records(db, inst_id) for inst_id in inst_ids}
    assert {inst_id: [p["title"] for p in recs.values()] for inst_id, recs in before.items()} == {
        inst_ids[1]: ["RUG"],
        inst_ids[0]: ["UT"],
    }

    report = await prune_superseded(db, apply=True)

    assert report["deleted"] == 1
    after = {inst_id: await latest_publication_records(db, inst_id) for inst_id in inst_ids}
    assert after == before


# ── Dropped keys in stored payloads ────────────────────────────────────────


@requires_db
async def test_strip_reports_then_rewrites_only_payloads_with_dropped_keys(db):
    journal = await _version(
        db,
        "openalex",
        "sources",
        "S1",
        {"id": "S1", "topic_share": [1], "topics": [2]},
        age_days=1,
    )
    work = await _version(
        db,
        "openalex",
        "works_stats",
        "W1",
        {"id": "W1", "abstract_inverted_index": {"T": [0]}, "publication_year": 2024},
        age_days=1,
    )
    product = await _version(db, "openaire", "work", "P1", {"descriptions": ["d"]}, age_days=1)
    await db.commit()
    # The passes roll the session back, which expires these instances.
    ids = [row.id for row in (journal, work, product)]
    unchanged = {
        row.id: (row.content_hash, row.harvested_at, row.publication_year)
        for row in (journal, work, product)
    }

    report = await strip_stored_payloads(db)

    assert report["mode"] == "dry-run" and report["rows"] == 2
    assert (await db.get(SourceRecord, ids[0])).payload["topic_share"] == [1]

    report = await strip_stored_payloads(db, apply=True, batch=1)
    rows = {row.id: row for row in (await db.execute(select(SourceRecord))).scalars()}

    assert rows[ids[0]].payload == {"id": "S1", "topics": [2]}
    assert rows[ids[1]].payload == {"id": "W1", "publication_year": 2024}
    assert rows[ids[2]].payload == {"descriptions": ["d"]}
    assert {
        row_id: (row.content_hash, row.harvested_at, row.publication_year)
        for row_id, row in rows.items()
    } == unchanged
    assert report["rows"] == 2
    assert report["payload_bytes_after"] < report["payload_bytes_before"]
    assert (await strip_stored_payloads(db, apply=True))["rows"] == 0


@requires_db
async def test_store_versions_writes_more_rows_than_one_statement_can_bind(db):
    """JUFO stores about 20,000 journals at once; 7 bind parameters per row
    would pass Postgres's 32,767 cap in one statement."""
    run = HarvestRun(
        source="jufo",
        entity_type="journal",
        status="completed",
        config_fingerprint="jufo-many",
        stats={},
    )
    db.add(run)
    await db.flush()
    records = [(f"{n:04d}-0000", {"jufo_id": str(n), "level": 1}) for n in range(5000)]

    stored = await store_versions(
        db, source="jufo", entity_type="journal", harvest_run_id=run.id, records=records
    )

    assert stored == 5000
    assert len(await _stored_ids(db)) == 5000


# ── Useless author-sweep payloads (jobs/oneoff/prune_sweep_payloads.py) ────

UT_ROR = "https://ror.org/006hf6230"


def _sweep_payload(doi, *authorships):
    return {"id": "W", "doi": f"https://doi.org/{doi}", "authorships": list(authorships)}


def _author(aid, *institutions):
    return {
        "author": {"id": f"https://openalex.org/{aid}"},
        "institutions": list(institutions),
    }


@requires_db
async def test_prune_sweep_payloads_keeps_own_confirmed_and_pure_payloads(db, institution_factory):
    """Only a payload that names no institution ROR, no author with a
    confirmed affiliation and no DOI of the works table is deleted, and
    only for its own institution. One with 100 authors stays, because
    OpenAlex cuts the list there. The dry run deletes nothing."""
    from jobs.oneoff.prune_sweep_payloads import prune_sweep_payloads

    ut = await institution_factory(code="ut", ror=UT_ROR)
    rug = await institution_factory(code="rug", ror="https://ror.org/012p63287")
    run = HarvestRun(source="pure", entity_type="works", status="completed", config_fingerprint="t")
    db.add(run)
    await db.flush()
    db.add_all(
        [
            Author(
                institution_id=ut.id,
                pure_uuid="p-in",
                name="In",
                confirmed=True,
                openalex_ids=["a-in"],
            ),
            Author(
                institution_id=ut.id,
                pure_uuid="p-out",
                name="Out",
                confirmed=False,
                openalex_ids=["a-out"],
            ),
            Work(
                institution_id=ut.id,
                pure_uuid="w1",
                title="Pure",
                norm_title="pure",
                year=2023,
                doi_normalized="10.1/pure",
                first_seen_run=run.id,
                last_seen_run=run.id,
            ),
        ]
    )
    await db.flush()
    useless = await _version(
        db,
        "openalex",
        "works_stats",
        "W-EXT",
        _sweep_payload("10.1/ext", _author("A-OUT", {"ror": "https://ror.org/02c2kyt77"})),
        age_days=30,
        institution_id=ut.id,
    )
    kept = [
        await _version(
            db,
            "openalex",
            "works_stats",
            pk,
            _sweep_payload(doi, *_authorships),
            age_days=30,
            institution_id=iid,
        )
        for pk, doi, _authorships, iid in (
            ("W-OWN", "10.1/own", [_author("A9", {"ror": UT_ROR})], ut.id),
            ("W-CONF", "10.1/conf", [_author("A-IN")], ut.id),
            ("W-PURE", "10.1/Pure", [_author("A9")], ut.id),
            ("W-CUT", "10.1/cut", [_author("A9")] * 100, ut.id),
            ("W-RUG", "10.1/rug", [_author("A9")], rug.id),
        )
    ]
    await db.commit()
    # The passes roll the session back, which expires these instances.
    useless_id, kept_ids = useless.id, sorted(row.id for row in kept)

    report = await prune_sweep_payloads(db, ut)

    assert report["mode"] == "dry-run"
    assert report["rows"] == 1 and report["deleted"] == 0 and report["payload_bytes"] > 0
    assert useless_id in await _stored_ids(db)

    # One id per committed range: every range is scanned whatever its size.
    await db.refresh(ut)  # the dry run's rollback expired the row
    report = await prune_sweep_payloads(db, ut, apply=True, batch=1)

    assert await _stored_ids(db) == kept_ids
    assert report["deleted"] == 1
    await db.refresh(ut)
    assert (await prune_sweep_payloads(db, ut, apply=True))["rows"] == 0


@requires_db
async def test_prune_sweep_payloads_refuses_an_institution_without_ror(db, institution_factory):
    """Without a ROR no payload can be told from the institution's own
    works, so the job stops before it selects anything."""
    from jobs.oneoff.prune_sweep_payloads import prune_sweep_payloads

    inst = await institution_factory(code="xx", ror=None)
    with pytest.raises(SystemExit, match="no ROR"):
        await prune_sweep_payloads(db, inst)
