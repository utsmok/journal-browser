"""ORCID harvest and evidence (work-people-sources rec 2).

Covers the wire-shape parsers (works DOI extraction, employment rows),
the never-auto-confirm rule for discovery candidates (the table
constraint and the absence of an orcid-works path for source='orcid'),
and the orcid-works cascade rung: a name-rung candidate confirms only
when the person's own ORCID claims exactly its matched works.
"""

import logging
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from tests.conftest import requires_db

from journal_browser.harvest.author_ids import resolve_author_ids
from journal_browser.harvest.author_orcid import (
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


def _summary(put_code, doi, title=None):
    ext_ids = SimpleNamespace(external_id=[SimpleNamespace(type="doi", value=doi)] if doi else [])
    return SimpleNamespace(
        put_code=put_code,
        external_ids=ext_ids,
        title=SimpleNamespace(title=SimpleNamespace(text=title)) if title else None,
    )


def _works_section(*summaries):
    return SimpleNamespace(group=[SimpleNamespace(work_summary=list(summaries))])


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
                    authorships=[{"a": "a-dana2", "n": "D. Mills"}],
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
    payload = _works_section(_summary(101, "10.1000/d1", "A paper"))
    payload.model_dump = lambda mode="python": {"group": []}
    return payload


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
        client = _FakeClient(_FakeActivities(works=_works_payload(), employments=None))
        ingest = IngestSession(db)
        await ingest.start_run("orcid", "person", "resync", {})
        for _ in range(2):
            stats = await sync_author(client, db, ingest, inst, author)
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
        # The fake works payload serializes to {"group": []} but carries
        # one summary, so the sync sees a non-empty section: ok.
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
        await sync_author(good, db, ingest, inst, author)
        await db.commit()
        bad = _FakeClient(_FakeActivities(exc=RuntimeError("503 upstream")))
        stats = await sync_author(bad, db, ingest, inst, author)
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
        stats = await sync_author(_FakeClient(None), db, ingest, inst, author)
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
        stats = await sync_author(_FakeClient(None), db, ingest, inst, author)
        assert stats["fetch_error"] == "invalid stored orcid"
