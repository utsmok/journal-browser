"""IngestSession — bookkeeping for one harvest run (ut-metadata idiom).

Append-only source_records versions (same payload re-harvested inserts
nothing), harvest_runs/harvest_state bookkeeping, per-page commits, and
per-record error isolation. A stored payload omits the top-level keys listed
in PAYLOAD_DROP_KEYS; content_hash still covers the full payload.
`store_raw_file` keeps file-level artifacts (CSVs, HTML) in the landing dir;
`apply_overrides` re-applies curated values after normalization so
re-ingestion never overwrites them.
"""

import hashlib
import json
import logging
import weakref
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from .config import get_settings
from .models import HarvestRun, HarvestState, ManualOverride, RawFile, SourceRecord
from .queries import bump_cache_epoch
from .runlocks import (
    LockState,
    acquire_run_lock,
    discard_run_lock,
    release_run_lock,
    run_lock_state,
)

logger = logging.getLogger(__name__)

BATCH_SIZE = 100


def content_hash(payload: Any) -> str:
    """Stable SHA-256 of a JSON-serializable payload."""
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _strip_nuls(value: Any) -> Any:
    """Recursively remove NUL bytes — Postgres JSONB rejects \\u0000."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {k: _strip_nuls(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_strip_nuls(v) for v in value]
    return value


# Top-level payload keys that are not stored. Audited 2026-11 against every
# reader of SourceRecord.payload in backend and frontend: none reads these
# keys, and each is derived data the source recomputes (OpenAlex topic
# shares, concepts, keywords, related-work lists, author name lists; Crossref
# reference lists). content_hash is computed before they are removed, so
# rows written before and after this list agree on what a new version is.
# OpenAlex referenced_works is kept (owner decision 2026-12-02): the cited
# works analysis (harvest/cited_works.py) is built on reference lists. Rows
# written before that date carry no referenced_works.
_OPENALEX_WORK_DROP_KEYS = frozenset(
    {
        "abstract_inverted_index",
        "concepts",
        "keywords",
        "related_works",
        "mesh",
    }
)
PAYLOAD_DROP_KEYS: dict[tuple[str, str], frozenset[str]] = {
    ("openalex", "sources"): frozenset({"topic_share"}),
    ("openalex", "works_stats"): _OPENALEX_WORK_DROP_KEYS,
    ("openalex", "work"): _OPENALEX_WORK_DROP_KEYS,
    ("openalex", "authors"): frozenset({"topic_share", "x_concepts", "raw_author_names"}),
    ("crossref", "work"): frozenset({"reference"}),
}


def _without_dropped_keys(source: str, entity_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    drop = PAYLOAD_DROP_KEYS.get((source, entity_type))
    if not drop:
        return payload
    return {k: v for k, v in payload.items() if k not in drop}


def _publication_year(payload: dict[str, Any]) -> int | None:
    """Projection column value: payload publication_year when it is an int
    (or an int-shaped string). NULL rows drop out of serving windows just
    like the old payload-text path."""
    year = payload.get("publication_year")
    if isinstance(year, bool):
        return None
    if isinstance(year, int):
        return year
    if isinstance(year, str) and year.isdigit():
        return int(year)
    return None


async def store_versions(
    session: AsyncSession,
    *,
    source: str,
    entity_type: str,
    harvest_run_id: int,
    records: list[tuple[str, dict[str, Any]]],
) -> int:
    """Append-only versions for (source_pk, payload) pairs outside one
    IngestSession's entity type: rows whose content hash already exists
    stay untouched (no new version, no new stamp), new content inserts.
    Returns the rows inserted."""
    if not records:
        return 0
    seen: dict[tuple[str, str], dict[str, Any]] = {}
    for source_pk, payload in records:
        full = _strip_nuls(payload)
        h = content_hash(full)
        seen.setdefault(
            (source_pk, h),
            {
                "source": source,
                "entity_type": entity_type,
                "source_pk": source_pk,
                "payload": _without_dropped_keys(source, entity_type, full),
                "publication_year": _publication_year(full),
                "content_hash": h,
                "harvest_run_id": harvest_run_id,
            },
        )
    rows = list(seen.values())
    # Postgres caps one statement at 32,767 bind parameters (7 per row).
    for start in range(0, len(rows), 4000):
        stmt = pg_insert(SourceRecord).values(rows[start : start + 4000])
        await session.execute(stmt.on_conflict_do_nothing())
    return len(seen)


class IngestSession:
    """One harvest run against one (source, entity_type, filter_set)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.run_id: int | None = None
        self.source: str | None = None
        self.entity_type: str | None = None
        self.filter_set: str | None = None
        self.institution_id: int | None = None
        self.records_seen: int = 0
        self.parse_failures: int = 0
        self._pending: list[dict[str, Any]] = []
        self._seen_keys: set[tuple[str, str]] = set()
        self._release_lock: weakref.finalize | None = None

    async def start_run(
        self,
        source: str,
        entity_type: str,
        filter_set: str,
        config: dict[str, Any],
        institution_id: int | None = None,
    ) -> int:
        self.source = source
        self.entity_type = entity_type
        self.filter_set = filter_set
        self.institution_id = institution_id
        self.records_seen = 0
        self.parse_failures = 0
        self._seen_keys.clear()
        # Close 'running' rows for this key whose process is gone. Only the
        # in-process exception path can mark a run 'failed', so a crashed
        # or killed process leaves its row running forever; a new start of
        # the same job is the one moment that state is provably dead. The
        # row's lock tells the two apart (runlocks): a held or unreadable
        # lock may belong to a process that still works, and that run keeps
        # its row and closes it itself (issn_portal run 1943 lost its
        # counts to a later run of the same key, 2026-12-21). A dead row
        # reads 'superseded' instead of 'failed', so the admin dashboard
        # shows no red after an overlapping re-run.
        #
        # The runs table carries no filter_set, so the key here is
        # (source, entity_type, institution). Every current job finishes
        # one run before starting the next (harvest_state is
        # last-writer-wins across filter_sets anyway), so this cannot
        # close a sibling filter_set's row except in a same-instant
        # overlap that already corrupts the state table.
        stale = (
            await self.session.scalars(
                select(HarvestRun.id).where(
                    HarvestRun.source == source,
                    HarvestRun.entity_type == entity_type,
                    (
                        HarvestRun.institution_id.is_(None)
                        if institution_id is None
                        else HarvestRun.institution_id == institution_id
                    ),
                    HarvestRun.status == "running",
                )
            )
        ).all()
        superseded = [run_id for run_id in stale if run_lock_state(run_id) is LockState.FREE]
        if superseded:
            closed = await self.session.execute(
                update(HarvestRun)
                .where(HarvestRun.id.in_(superseded), HarvestRun.status == "running")
                .values(
                    status="superseded",
                    finished_at=datetime.now(UTC),
                    stats={"error": "stale: superseded by a newer run of the same job"},
                )
                .returning(HarvestRun.id)
            )
            logger.warning(
                "Superseded stale running harvest run(s) %s for %s/%s",
                closed.scalars().all(),
                source,
                entity_type,
            )
        run = HarvestRun(
            source=source,
            entity_type=entity_type,
            institution_id=institution_id,
            status="running",
            config_fingerprint=content_hash(config),
            stats={},
        )
        self.session.add(run)
        await self.session.flush()
        assert run.id is not None
        self.run_id = run.id
        lock_fd = acquire_run_lock(self.run_id)
        if lock_fd is not None:
            # finish_run() releases the lock. A session dropped without one
            # (an abandoned job) releases it here, so its run stops looking
            # alive to the reaper.
            self._release_lock = weakref.finalize(self, release_run_lock, lock_fd, self.run_id)
        logger.info("Started harvest run %s for %s/%s", run.id, source, entity_type)
        return self.run_id

    async def ingest_record(self, source_pk: str, payload: dict[str, Any]) -> tuple[str, str]:
        """Store a record version if new. Returns (kind, content_hash)."""
        assert self.run_id is not None and self.source and self.entity_type, (
            "call start_run() first"
        )
        self.records_seen += 1
        full = _strip_nuls(payload)
        h = content_hash(full)
        key = (source_pk, h)
        if key in self._seen_keys:
            return "duplicate", h
        exists = await self.session.scalar(
            select(SourceRecord.id).where(
                SourceRecord.source == self.source,
                SourceRecord.entity_type == self.entity_type,
                SourceRecord.source_pk == source_pk,
                SourceRecord.content_hash == h,
            )
        )
        if exists is not None:
            self._seen_keys.add(key)
            return "duplicate", h
        self._seen_keys.add(key)
        self._pending.append(
            {
                "source": self.source,
                "entity_type": self.entity_type,
                "source_pk": source_pk,
                "payload": _without_dropped_keys(self.source, self.entity_type, full),
                "publication_year": _publication_year(full),
                "content_hash": h,
                "harvest_run_id": self.run_id,
            }
        )
        if len(self._pending) >= BATCH_SIZE:
            await self._flush()
        return "new", h

    async def ingest_records(self, records: list[tuple[str, dict[str, Any]]]) -> int:
        """Page-bulk ingest_record: one dedupe SELECT + one buffered INSERT
        set for the whole page. Same bookkeeping (records_seen, duplicate
        memo, pending store) as the per-record path."""
        assert self.run_id is not None and self.source and self.entity_type, (
            "call start_run() first"
        )
        self.records_seen += len(records)
        dedup: dict[tuple[str, str], dict[str, Any]] = {}
        for source_pk, payload in records:
            full = _strip_nuls(payload)
            key = (source_pk, content_hash(full))
            if key in self._seen_keys:
                continue
            dedup[key] = {
                "source": self.source,
                "entity_type": self.entity_type,
                "source_pk": source_pk,
                "payload": _without_dropped_keys(self.source, self.entity_type, full),
                "publication_year": _publication_year(full),
                "content_hash": key[1],
                "harvest_run_id": self.run_id,
            }
        if not dedup:
            return 0
        existing = await self.session.execute(
            select(SourceRecord.source_pk, SourceRecord.content_hash).where(
                SourceRecord.source == self.source,
                SourceRecord.entity_type == self.entity_type,
                tuple_(SourceRecord.source_pk, SourceRecord.content_hash).in_(list(dedup)),
            )
        )
        for row_key in existing.all():
            key = (row_key[0], row_key[1])
            dedup.pop(key, None)
            self._seen_keys.add(key)
        self._seen_keys.update(dedup)
        self._pending.extend(dedup.values())
        if len(self._pending) >= BATCH_SIZE:
            await self._flush()
        return len(dedup)

    async def record_parse_failure(self, detail: dict[str, Any]) -> None:
        """Count + log one record that could not be parsed/isolated."""
        assert self.run_id is not None, "call start_run() first"
        self.parse_failures += 1
        self.records_seen += 1
        logger.warning(
            "parse failure %s/%s: %s",
            self.source,
            detail.get("source_pk"),
            detail.get("reason"),
        )

    async def finish_run(self, status: str, stats: dict[str, Any] | None = None) -> dict:
        """Close the run and drop its liveness lock, also when the close is
        discarded because a newer run superseded this one."""
        try:
            return await self._close_run(status, stats)
        finally:
            if self._release_lock is not None:
                self._release_lock()

    async def _close_run(self, status: str, stats: dict[str, Any] | None = None) -> dict:
        assert self.run_id is not None, "call start_run() first"
        await self._flush()
        final = dict(stats or {})
        final.setdefault("records_seen", self.records_seen)
        final.setdefault("parse_failures", self.parse_failures)
        final["records_stored"] = await self.session.scalar(
            select(func.count())
            .select_from(SourceRecord)
            .where(SourceRecord.harvest_run_id == self.run_id)
        )
        # Close only a run still marked running: a newer start_run of the
        # same job key may have superseded this one while this process was
        # still working without a liveness lock (production rows 47/50,
        # 2026-10-26, before run locks existed). A zombie finish must not
        # flip that row back to completed nor rewrite harvest_state under a
        # dead run id.
        closed = await self.session.scalar(
            update(HarvestRun)
            .where(HarvestRun.id == self.run_id, HarvestRun.status == "running")
            .values(status=status, finished_at=datetime.now(UTC), stats=final)
            .returning(HarvestRun.id)
        )
        if closed is None:
            logger.warning(
                "Run %s finished as %r after a newer run superseded it; "
                "discarding close (row stays superseded, harvest_state untouched)",
                self.run_id,
                status,
            )
            return final
        # Every close invalidates epoch-keyed caches: per-page commits can
        # have changed serving state before the close, on either status.
        await bump_cache_epoch(self.session)
        await self.session.execute(
            pg_insert(HarvestState)
            .values(
                source=self.source,
                entity_type=self.entity_type,
                filter_set=self.filter_set,
                institution_id=self.institution_id,
                status=status,
                stats=final,
                last_run_id=self.run_id,
                updated_at=func.now(),
            )
            .on_conflict_do_update(
                # The two partial unique indexes have different column sets:
                # the global one has no institution_id column to name.
                index_elements=(
                    ["source", "entity_type", "filter_set", "institution_id"]
                    if self.institution_id is not None
                    else ["source", "entity_type", "filter_set"]
                ),
                index_where=(
                    text("institution_id IS NOT NULL")
                    if self.institution_id is not None
                    else text("institution_id IS NULL")
                ),
                set_={
                    "status": status,
                    "stats": final,
                    "last_run_id": self.run_id,
                    "updated_at": func.now(),
                },
            )
        )
        logger.info("Finished harvest run %s as %s: %s", self.run_id, status, final)
        return final

    async def commit(self) -> None:
        """Flush pending writes and commit. Call after every page/batch so an
        interrupted run loses at most one page."""
        await self._flush()
        await self.session.commit()

    async def _flush(self) -> None:
        if self._pending:
            # DO NOTHING on the version constraint: a concurrent run (or a
            # run racing our own dedupe SELECT) can commit the identical
            # (source, entity_type, source_pk, content_hash) row between
            # the check and this insert; skipping is the correct outcome —
            # the version is already recorded, just under another run id.
            await self.session.execute(
                pg_insert(SourceRecord).on_conflict_do_nothing(
                    index_elements=[
                        "source",
                        "entity_type",
                        "source_pk",
                        "content_hash",
                    ]
                ),
                self._pending,
            )
            self._pending.clear()


async def reap_orphaned_runs(session: AsyncSession) -> list[HarvestRun]:
    """Fail every 'running' run whose process is gone; return the ones closed.

    Only the in-process exception path marks a run failed, so a process
    killed under it (container recreate, OOM) left its row 'running'
    forever: run 408, 2026-11-22. Each row's flock tells the two apart (see
    runlocks). A run whose lock is held, or cannot be checked, is left
    alone. harvest_state is untouched: it still describes the last run
    that finished. Callers commit.
    """
    running = (
        await session.scalars(select(HarvestRun).where(HarvestRun.status == "running"))
    ).all()
    orphaned = [run for run in running if run_lock_state(run.id) is LockState.FREE]
    if not orphaned:
        return []
    now = datetime.now(UTC)
    closed = await session.execute(
        update(HarvestRun)
        .where(
            HarvestRun.id.in_([run.id for run in orphaned]),
            HarvestRun.status == "running",
        )
        .values(
            status="failed",
            finished_at=now,
            stats={"error": f"orphaned: process gone at {now:%Y-%m-%dT%H:%M:%SZ}"},
        )
        .returning(HarvestRun.id)
    )
    reaped = set(closed.scalars().all())
    if not reaped:
        return []
    for run_id in reaped:
        discard_run_lock(run_id)
    # Any close invalidates epoch-keyed caches: per-page commits may have
    # changed served rows before the process died.
    await bump_cache_epoch(session)
    logger.warning("Failed %s orphaned harvest run(s): %s", len(reaped), sorted(reaped))
    return [run for run in orphaned if run.id in reaped]


async def store_raw_file(
    session: AsyncSession,
    source: str,
    entity_type: str,
    url: str,
    data: bytes,
    suffix: str,
    source_pk: str = "",
    harvest_run_id: int | None = None,
) -> tuple[Path, str, bool]:
    """Write bytes to the landing dir unless this exact version exists.

    Returns (path, sha256, is_new_version). Files are content-addressed:
    landing/<source>/<entity_type>/<sha256><suffix>. A re-fetch of the same
    version touches the file, so its mtime is the last time it was fetched.
    """
    h = sha256_bytes(data)
    landing = Path(get_settings().landing_dir) / source / entity_type
    landing.mkdir(parents=True, exist_ok=True)
    path = landing / f"{h}{suffix}"
    is_new = not path.exists()
    if is_new:
        path.write_bytes(data)
    else:
        path.touch()
    await session.execute(
        pg_insert(RawFile)
        .values(
            source=source,
            entity_type=entity_type,
            source_pk=source_pk,
            url=url,
            content_hash=h,
            path=str(path),
            size_bytes=len(data),
            harvest_run_id=harvest_run_id,
        )
        .on_conflict_do_nothing(
            index_elements=["source", "entity_type", "source_pk", "content_hash"]
        )
    )
    return path, h, is_new


async def apply_overrides(
    session: AsyncSession, table_name: str, row_key: str, obj: Any, fields: list[str]
) -> int:
    """Apply ManualOverride values onto a normalized ORM object.

    Called by every normalizer AFTER its upsert; overrides win over any
    re-ingested value. Returns the number of fields applied.
    """
    rows = (
        (
            await session.execute(
                select(ManualOverride).where(
                    ManualOverride.table_name == table_name,
                    ManualOverride.row_key == row_key,
                    ManualOverride.field.in_(fields),
                )
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        setattr(obj, row.field, row.value)
    return len(rows)
