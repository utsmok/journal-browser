"""ORCID harvest and evidence (work-people-sources rec 2).

Covers the wire-shape parsers (works DOI extraction, employment rows),
the never-auto-confirm rule for discovery candidates (the table
constraint and the absence of an orcid-works path for source='orcid'),
and the orcid-works cascade rung: a name-rung candidate confirms only
when the person's own ORCID claims exactly its matched works.
"""

import logging
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from bibliocanon.person_match import bare_orcid
from bibliofabric.orcid import OrcidClient
from bibliofabric.orcid.models import (
    EmploymentsSection,
    ExpandedResult,
    ExternalId,
    ExternalIds,
    TextValue,
    Title,
    WorkGroup,
    WorksSection,
    WorkSummary,
)
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

from conftest import requires_db
from journal_browser.harvest.author_ids import resolve_author_ids
from journal_browser.harvest.author_orcid import (
    _discovery_fresh_uuids,
    _discovery_pool,
    employment_entries,
    employment_rows,
    harvest_author_orcid,
    sync_author,
    works_dois,
)
from journal_browser.ingest import IngestSession
from journal_browser.models import (
    Author,
    AuthorIdentity,
    AuthorOrcidCandidate,
    AuthorOrcidRecord,
    AuthorOrcidWork,
    HarvestRun,
    OpenalexWork,
    PureOrg,
    PurePerson,
    Work,
    WorkPureAuthor,
)

pytestmark = pytest.mark.anyio

UT_ROR = "https://ror.org/006hf6230"
ORCID_P1 = "0000-0002-1825-0097"
ORCID_X = "0000-0009-3333-3333"


def _summary(put_code, doi, title=None):
    """A real WorkSummary the way the ORCID wire models it (aliases on,
    DOIs under external-ids)."""
    ext_ids = ExternalIds(external_id=[ExternalId(type="doi", value=doi)] if doi else [])
    return WorkSummary(
        put_code=put_code,
        external_ids=ext_ids,
        title=Title(title=TextValue(value=title)) if title else None,
    )


def _works_section(*summaries):
    return WorksSection(group=[WorkGroup(work_summary=list(summaries))])


FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str):
    import json

    return json.load(open(FIXTURES / name))


class TestRealWireShapes:
    """The parsers against sections recorded from the live ORCID API
    (fixtures captured 2026-11-30): typed bibliofabric models, alias-keyed
    wire payloads, SafeStr fields."""

    def test_works_dois_on_recorded_section(self):
        works = WorksSection.model_validate(_fixture("orcid_works_section.json"))
        dois = works_dois(works)
        assert dois, "the recorded section carries DOI works"
        for put_code, doi, title in dois:
            assert isinstance(put_code, int)
            assert doi.startswith("10.")
            assert title is None or isinstance(title, str)

    def test_employment_rows_on_recorded_section(self):
        section = EmploymentsSection.model_validate(_fixture("orcid_employments_section.json"))
        entries = employment_entries(section)
        assert len(entries) == 3
        rows = employment_rows(1, "p-1", entries)
        assert [r["org_name"] for r in rows] == [
            "Universite de Lille",
            "École Normale Supérieure de Lyon",
            "University of Twente",
        ]
        assert rows[0]["org_ror"] is None
        assert rows[1]["org_ror"] == "04zmssz18"
        assert rows[2]["org_ror"] == "006hf6230"
        assert rows[2]["start_date"] == "2005-04-01"
        # The payload column keeps the raw wire dict verbatim.
        assert all(r["payload"] == e for r, e in zip(rows, entries, strict=True))

    def test_expanded_search_hit_fields(self):
        hits = [
            ExpandedResult.model_validate(raw)
            for raw in _fixture("orcid_expanded_search.json")["results"]
        ]
        assert hits
        assert bare_orcid(hits[0].orcid_id) == "0000-0002-5836-5569"
        assert hits[0].family_names == "Schönherr"


class TestDiscoveryFreshness:
    """Discovery freshness is one grouped query for the whole pool, not
    one SELECT per ORCID-less author (58k+ on the live roster)."""

    @requires_db
    async def test_fresh_uuids_in_one_query(self, db, institution_factory):
        inst = await institution_factory(code="ut", ror=UT_ROR)
        db.add_all(
            [
                Author(institution_id=inst.id, pure_uuid=f"p-{n}", name=f"Author {n}")
                for n in range(3)
            ]
        )
        db.add(AuthorOrcidCandidate(institution_id=inst.id, author_pure_uuid="p-0", orcid=ORCID_P1))
        await db.commit()
        pool = await _discovery_pool(db, inst)
        assert len(pool) == 3

        counter = {"selects": 0}

        def _count(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT"):
                counter["selects"] += 1

        bind = db.get_bind()
        event.listen(bind, "before_cursor_execute", _count)
        try:
            fresh = await _discovery_fresh_uuids(db, inst, pool, timedelta(days=30))
        finally:
            event.remove(bind, "before_cursor_execute", _count)
        assert fresh == {"p-0"}
        assert counter["selects"] <= 2

    @requires_db
    async def test_empty_pool_is_no_query(self, db, institution_factory):
        inst = await institution_factory(code="ut", ror=UT_ROR)
        fresh = await _discovery_fresh_uuids(db, inst, [], timedelta(days=30))
        assert fresh == set()

    @requires_db
    async def test_pool_beyond_the_bind_limit(self, db, institution_factory):
        """The live UT pool of about 58,000 ORCID-less authors passed as an
        IN list exceeded asyncpg's 32,767 bind parameters and failed the run."""
        inst = await institution_factory(code="ut", ror=UT_ROR)
        db.add(Author(institution_id=inst.id, pure_uuid="p-0", name="Author 0"))
        await db.flush()
        db.add(AuthorOrcidCandidate(institution_id=inst.id, author_pure_uuid="p-0", orcid=ORCID_P1))
        await db.commit()
        pool = cast(list[Author], [SimpleNamespace(pure_uuid=f"p-{n}") for n in range(40_000)])
        fresh = await _discovery_fresh_uuids(db, inst, pool, timedelta(days=30))
        assert fresh == {"p-0"}


class TestRotatingSlice:
    def test_slice_is_budget_sized_and_moves_by_day(self):
        """The first live discovery run searched every ORCID-less author
        (about 58,000) because the slice rotated the pool but never cut it
        to the 300-author budget."""
        from journal_browser.harvest.author_orcid import _rotating_slice

        rows = list(range(10))
        day1 = _rotating_slice(rows, 3, day_ordinal=1)
        day2 = _rotating_slice(rows, 3, day_ordinal=2)
        assert day1 == [3, 4, 5] and day2 == [6, 7, 8]
        assert _rotating_slice(rows, 3, day_ordinal=3) == [9, 0, 1]
        assert _rotating_slice(rows, 20, day_ordinal=1) == rows


class TestWorksDois:
    def test_extracts_put_code_doi_and_title(self):
        section = _works_section(_summary(101, "https://doi.org/10.1000/W1", "A paper"))
        assert works_dois(section) == [(101, "10.1000/w1", "A paper")]

    def test_skips_entries_without_doi(self):
        assert works_dois(_works_section(_summary(103, None))) == []

    def test_none_section_is_empty(self):
        assert works_dois(None) == []


class TestEmploymentRows:
    def _entry(self, **over):
        entry = {
            "put-code": 7,
            "organization": {
                "name": "University of Twente",
                "disambiguated-organization": {
                    "disambiguation-source": "ROR",
                    "disambiguated-organization-identifier": "https://ror.org/006hf6230",
                },
            },
            "department-name": "SOR",
            "role-title": "Lecturer",
            "start-date": {"year": {"value": "2019"}, "month": {"value": "3"}},
            "end-date": None,
        }
        entry.update(over)
        return entry

    def test_row_fields_from_wire_dict(self):
        rows = employment_rows(1, "p-1", [self._entry()])
        assert len(rows) == 1
        row = rows[0]
        assert row["org_name"] == "University of Twente"
        assert row["org_ror"] == "006hf6230"
        assert row["start_date"] == "2019-3"
        assert row["end_date"] is None
        assert row["entry_index"] == 0

    def test_non_ror_disambiguation_stores_no_ror(self):
        rows = employment_rows(1, "p-1", [self._entry(organization={"name": "X"})])
        assert rows[0]["org_ror"] is None

    def test_entry_without_org_name_is_dropped(self):
        assert employment_rows(1, "p-1", [self._entry(organization={})]) == []

    def test_employment_entries_reads_wrapper_dicts(self):
        entry = self._entry()
        section = SimpleNamespace(
            affiliation_group=[SimpleNamespace(summaries=[{"employment-summary": entry}])]
        )
        assert employment_entries(section) == [entry]


class TestDiscoveryNeverConfirms:
    """A name-only ORCID suggestion lands as a candidate and stays one:
    the table constraint refuses a confirmed discovery row, and the
    cascade never stores a source='orcid' row from the discovery pass."""

    async def test_candidate_row_cannot_be_confirmed(self, db, institution_factory):
        inst = await institution_factory(code="ut", ror=UT_ROR)
        db.add(
            AuthorOrcidCandidate(
                institution_id=inst.id,
                author_pure_uuid="p-1",
                orcid=ORCID_P1,
                given_names="Mandy",
                family_names="Velthuis",
                institution_names=["University of Twente"],
                search_query="Mandy Velthuis",
                result_rank=1,
            )
        )
        row = AuthorIdentity(
            institution_id=inst.id,
            author_pure_uuid="p-1",
            source="orcid",
            external_id=ORCID_P1,
            status="confirmed",
            method="orcid-search",
            confidence=0.95,
            n_works=0,
        )
        db.add(row)
        with pytest.raises(IntegrityError):
            await db.flush()

    async def test_resolve_stores_no_orcid_rows(self, db, institution_factory):
        inst = await institution_factory(code="ut", ror=UT_ROR)
        db.add(
            PurePerson(
                institution_id=inst.id,
                uuid="p-1",
                name="Mandy Velthuis",
                payload={
                    "cerif": {
                        "first_names": "Mandy",
                        "family_names": "Velthuis",
                        "affiliations": [],
                    }
                },
            )
        )
        await resolve_author_ids(db, inst, run_sweeps=False)
        rows = (
            (await db.execute(select(AuthorIdentity).where(AuthorIdentity.source == "orcid")))
            .scalars()
            .all()
        )
        assert rows == []


@requires_db
class TestOrcidWorksRung:
    async def _fixture(self, db, institution_factory):
        inst = await institution_factory(code="ut", ror=UT_ROR)
        db.add(PureOrg(institution_id=inst.id, uuid="dept", name="Science", org_type="faculty"))
        db.add(
            PurePerson(
                institution_id=inst.id,
                uuid="p-dana",
                orcid=ORCID_P1,
                name="Dana Mills",
                payload={
                    "cerif": {
                        "first_names": "Dana",
                        "family_names": "Mills",
                        "affiliations": ["dept"],
                    }
                },
            )
        )
        run = HarvestRun(
            source="pure", entity_type="works", status="completed", config_fingerprint="t"
        )
        db.add(run)
        await db.flush()

        def _work(uuid, doi):
            return Work(
                institution_id=inst.id,
                pure_uuid=uuid,
                title=f"Work {uuid}",
                norm_title=f"work {uuid}",
                year=2023,
                doi_normalized=doi,
                first_seen_run=run.id,
                last_seen_run=run.id,
            )

        db.add_all([_work("w1", "10.1000/d1"), _work("w2", "10.1000/d2")])
        await db.flush()
        db.add(
            Author(
                institution_id=inst.id,
                pure_uuid="p-dana",
                name="Dana Mills",
                orcid=ORCID_P1,
            )
        )
        db.add_all(
            [
                WorkPureAuthor(
                    institution_id=inst.id,
                    work_pure_uuid="w1",
                    person_uuid="p-dana",
                    position=0,
                    first_names="Dana",
                    family_names="Mills",
                    affiliations=["dept"],
                ),
                # OpenAlex fragmentation: an initials-only A-id on w2,
                # so the rung lands a conflicted candidate.
                WorkPureAuthor(
                    institution_id=inst.id,
                    work_pure_uuid="w2",
                    person_uuid="p-dana",
                    position=1,
                    first_names="D.",
                    family_names="Mills",
                    affiliations=["dept"],
                ),
            ]
        )
        db.add_all(
            [
                OpenalexWork(
                    institution_id=inst.id,
                    w_id="W-1",
                    doi_normalized="10.1000/d1",
                    title="OA d1",
                    year=2023,
                    work_type="article",
                    authorships=[{"a": "a-dana", "n": "Dana Mills"}],
                ),
                OpenalexWork(
                    institution_id=inst.id,
                    w_id="W-2",
                    doi_normalized="10.1000/d2",
                    title="OA d2",
                    year=2023,
                    work_type="article",
                    # A foreign orcid on the initials-only A-id makes it
                    # contrary evidence (never-co-listed orcid-compatible
                    # shards are twins now), so the rung lands a
                    # conflicted candidate the claims can upgrade.
                    authorships=[{"a": "a-dana2", "n": "D. Mills", "o": ORCID_X}],
                ),
            ]
        )
        await db.flush()
        return inst

    async def _rung_row(self, db):
        return (
            (
                await db.execute(
                    select(AuthorIdentity).where(
                        AuthorIdentity.source == "openalex", AuthorIdentity.external_id == "a-dana"
                    )
                )
            )
            .scalars()
            .one()
        )

    async def test_full_claim_set_confirms(self, db, institution_factory):
        inst = await self._fixture(db, institution_factory)
        # The w2 rival id is initials-only, so the name rung lands a
        # conflicted candidate. The person's own ORCID record claims w1
        # and nothing on the rival id's work: the claim set matches the
        # primary binding exactly, so the row confirms.
        db.add(
            AuthorOrcidRecord(
                institution_id=inst.id, author_pure_uuid="p-dana", orcid=ORCID_P1, status="ok"
            )
        )
        db.add_all(
            [
                AuthorOrcidWork(
                    institution_id=inst.id,
                    author_pure_uuid="p-dana",
                    work_pure_uuid="w1",
                    doi_normalized="10.1000/d1",
                ),
            ]
        )
        await db.commit()
        await resolve_author_ids(db, inst, run_sweeps=False)
        await db.commit()
        row = await self._rung_row(db)
        print("ROW:", row.status, row.method, row.evidence)
        assert (row.status, row.method) == ("confirmed", "orcid-works")
        assert row.orcid_corroborated is True
        assert row.evidence["orcid_works_claimed"] == 1

    async def test_unclaimed_matched_work_keeps_candidate(self, db, institution_factory):
        inst = await self._fixture(db, institution_factory)
        # No ORCID claims stored: the contested name rung stays candidate.
        await db.commit()
        await resolve_author_ids(db, inst, run_sweeps=False)
        await db.commit()
        row = await self._rung_row(db)
        assert row.method in ("name-exact", "name-initials")
        assert row.status == "candidate"


@requires_db
class TestHarvestJobShape:
    async def test_harvest_stats_keys_present(self, db, institution_factory, caplog):
        """The pass runs without a client when nothing is stale and
        reports its stat keys (idempotent re-run shape)."""
        caplog.set_level(logging.WARNING)
        inst = await institution_factory(code="ut", ror=UT_ROR)
        stats = await harvest_author_orcid(db, inst)
        await db.commit()
        assert stats["orcid_authors"] == 0
        assert stats["synced"] == 0
        assert "discovery_candidates" in stats


class _FakeActivities:
    def __init__(self, works=None, employments=None, exc=None):
        self._works = works
        self._employments = employments
        self._exc = exc
        self.works = self._call
        self.employments = self._call

    def _payload(self, value):
        return value

    async def _call(self, orcid):
        if self._exc is not None:
            raise self._exc
        return self._works


class _FakeClient:
    def __init__(self, activities):
        self.activities = activities


def _works_payload():
    """A real WorksSection carrying one DOI match for w1; model_dump is
    native, so the source_records payload is the full section JSON."""
    return _works_section(_summary(101, "10.1000/d1", "A paper"))


@requires_db
class TestSyncAuthorIdempotence:
    async def _author(self, db, institution_factory):
        inst = await institution_factory(code="ut", ror=UT_ROR)
        db.add(
            Author(
                institution_id=inst.id,
                pure_uuid="p-dana",
                name="Dana Mills",
                orcid=ORCID_P1,
            )
        )
        await db.commit()
        return inst, (
            await db.execute(
                select(Author).where(Author.institution_id == inst.id, Author.pure_uuid == "p-dana")
            )
        ).scalar_one()

    async def test_resync_of_existing_record_succeeds(self, db, institution_factory):
        """A second sync (TTL re-run or --refresh) upserts instead of
        violating the (institution, author) primary key."""
        inst, author = await self._author(db, institution_factory)
        run = HarvestRun(
            source="pure", entity_type="works", status="completed", config_fingerprint="t"
        )
        db.add(run)
        await db.flush()
        db.add(
            Work(
                institution_id=inst.id,
                pure_uuid="w1",
                title="Work w1",
                norm_title="work w1",
                year=2023,
                doi_normalized="10.1000/d1",
                first_seen_run=run.id,
                last_seen_run=run.id,
            )
        )
        await db.commit()
        client = _FakeClient(
            _FakeActivities(
                works=_works_payload(),
                employments=EmploymentsSection.model_validate(
                    _fixture("orcid_employments_section.json")
                ),
            )
        )
        ingest = IngestSession(db)
        await ingest.start_run("orcid", "person", "resync", {})
        for _ in range(2):
            stats = await sync_author(cast(OrcidClient, client), db, ingest, inst, author)
            await db.commit()
        await ingest.finish_run("completed", {})
        assert stats["fetch_error"] is None
        records = (
            (
                await db.execute(
                    select(AuthorOrcidRecord).where(AuthorOrcidRecord.author_pure_uuid == "p-dana")
                )
            )
            .scalars()
            .all()
        )
        assert len(records) == 1
        assert records[0].status == "ok"
        assert records[0].works_matched == 1

    async def test_error_resync_keeps_prior_work_rows(self, db, institution_factory):
        """A failed re-read must not wipe the last good evidence."""
        inst, author = await self._author(db, institution_factory)
        good = _FakeClient(_FakeActivities(works=_works_payload(), employments=None))
        db.add(
            Work(
                institution_id=inst.id,
                pure_uuid="w1",
                title="Work w1",
                norm_title="work w1",
                year=2023,
                doi_normalized="10.1000/d1",
                first_seen_run=1,
                last_seen_run=1,
            )
        )
        run = HarvestRun(
            source="pure", entity_type="works", status="completed", config_fingerprint="t"
        )
        db.add(run)
        await db.commit()
        ingest = IngestSession(db)
        await ingest.start_run("orcid", "person", "resync", {})
        await sync_author(cast(OrcidClient, good), db, ingest, inst, author)
        await db.commit()
        bad = _FakeClient(_FakeActivities(exc=RuntimeError("503 upstream")))
        stats = await sync_author(cast(OrcidClient, bad), db, ingest, inst, author)
        await db.commit()
        assert stats["fetch_error"] is not None
        works = (
            (
                await db.execute(
                    select(AuthorOrcidWork).where(AuthorOrcidWork.author_pure_uuid == "p-dana")
                )
            )
            .scalars()
            .all()
        )
        assert [w.work_pure_uuid for w in works] == ["w1"]
        record = (
            await db.execute(
                select(AuthorOrcidRecord).where(AuthorOrcidRecord.author_pure_uuid == "p-dana")
            )
        ).scalar_one()
        assert record.status == "error"

    async def test_invalid_stored_orcid_is_skipped(self, db, institution_factory):
        inst, _author = await self._author(db, institution_factory)
        author = Author(institution_id=inst.id, pure_uuid="p-bad", name="B", orcid="not-an-orcid")
        db.add(author)
        await db.commit()
        ingest = IngestSession(db)
        await ingest.start_run("orcid", "person", "resync", {})
        stats = await sync_author(cast(OrcidClient, _FakeClient(None)), db, ingest, inst, author)
        assert stats["fetch_error"] == "invalid stored orcid"

    async def test_checksum_failure_is_skipped(self, db, institution_factory):
        inst, _author = await self._author(db, institution_factory)
        author = Author(
            institution_id=inst.id, pure_uuid="p-ck", name="C", orcid="0000-0002-1825-0098"
        )
        db.add(author)
        await db.commit()
        ingest = IngestSession(db)
        await ingest.start_run("orcid", "person", "resync", {})
        stats = await sync_author(cast(OrcidClient, _FakeClient(None)), db, ingest, inst, author)
        assert stats["fetch_error"] == "invalid stored orcid"

    def test_lowercase_check_character_is_valid(self):
        """bare_orcid() lower-cases stored iDs; the first live run skipped
        all 896 University of Twente ORCIDs that end in a check X."""
        from journal_browser.harvest.author_orcid import _valid_orcid

        assert _valid_orcid("0000-0001-9218-617x")
        assert _valid_orcid("0000-0001-9218-617X")
        assert not _valid_orcid("0000-0001-9218-6170")


@requires_db
class TestStaleSelection:
    async def test_error_rows_retry_after_a_day_and_runs_are_capped(
        self, db, institution_factory, monkeypatch
    ):
        """A failed read (quota, outage) comes back the next day instead of
        after the 30-day window, and one run reads at most
        orcid_max_authors_per_run authors, never-read authors first."""
        from datetime import UTC, datetime

        from journal_browser.config import reset_settings_cache
        from journal_browser.harvest.author_orcid import _stale_orcid_authors
        from journal_browser.models import AuthorOrcidRecord

        inst = await institution_factory(code="ut", ror=UT_ROR)
        now = datetime.now(UTC)
        for uuid in ("p-new", "p-err-old", "p-err-fresh", "p-ok"):
            db.add(Author(institution_id=inst.id, pure_uuid=uuid, name=uuid, orcid=ORCID_P1))
        await db.flush()
        for uuid, status, age in (
            ("p-err-old", "error", timedelta(days=2)),
            ("p-err-fresh", "error", timedelta(hours=2)),
            ("p-ok", "ok", timedelta(days=2)),
        ):
            db.add(
                AuthorOrcidRecord(
                    institution_id=inst.id,
                    author_pure_uuid=uuid,
                    orcid=ORCID_P1,
                    status=status,
                    fetched_at=now - age,
                )
            )
        await db.commit()
        stale = await _stale_orcid_authors(db, inst, ttl=timedelta(days=30), refresh=False)
        assert [a.pure_uuid for a in stale] == ["p-new", "p-err-old"]

        monkeypatch.setenv("JB_ORCID_MAX_AUTHORS_PER_RUN", "1")
        reset_settings_cache()
        try:
            stats = await harvest_author_orcid(
                db,
                inst,
                client=cast(OrcidClient, _FakeClient(_FakeActivities(exc=RuntimeError("quota")))),
                discover=False,
            )
        finally:
            reset_settings_cache()
        assert stats["orcid_authors"] == 2 and stats["orcid_authors_this_run"] == 1
