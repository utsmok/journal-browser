"""Regression tests for the works-slice harvest fixes (issue register C2,
C3, E1, O1, O2) and for pure-cerif no longer writing work_pure_authors (E6,
owner A): the nightly backfill is the single owner of those edges.

- C2: a budget-stopped or failed stats listing must not full-replace the
  aggregate tables and must not close as a clean completed run.
- C3: a --full-sweep Pure harvest retires only within the swept years and
  refuses retirement on a capped listing, a year that returned nothing,
  or an absent share over the sane bound.
- E1: enrich and harvest_work_funders reuse the newest stored OpenAlex
  work payload (entity 'work' or 'works_stats') before GETting, and
  derive_work_partners reads both entity types.
- O1: derive_work_partners records a harvest_runs row (and so bumps the
  cache epoch). O2: build_openalex_works bumps the cache epoch.
"""

import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import bibliofabric.openalex as bf_openalex
from bibliofabric.openalex import Work as OpenAlexWork
from sqlalchemy import func, select

from conftest import journal_factory, requires_db
from journal_browser.harvest.enrich import enrich_openalex
from journal_browser.harvest.institution_stats import harvest_institution_stats
from journal_browser.harvest.openalex_works import rebuild_openalex_works
from journal_browser.harvest.pure import harvest_pure_years
from journal_browser.harvest.pure import pipeline as pure_pipeline
from journal_browser.harvest.work_funders import harvest_work_funders
from journal_browser.harvest.work_partners import derive_work_partners
from journal_browser.ingest import content_hash
from journal_browser.models import (
    HarvestRun,
    InstitutionTrend,
    InstitutionWorksStats,
    SourceRecord,
    Work,
    WorkFunder,
    WorkIdentity,
    WorkPartner,
    WorkPureAuthor,
)
from journal_browser.models import (
    OpenalexWork as OpenalexWorkRow,
)
from journal_browser.queries import bump_cache_epoch, cache_epoch

OAI_NS = "http://www.openarchives.org/OAI/2.0/"
DC_NS = "http://purl.org/dc/elements/1.1/"


def _oai_record(uuid: str, year: int) -> ET.Element:
    """Minimal oai_dc ListRecords <record> the Pure pipeline can ingest."""
    return ET.fromstring(
        f'<oai:record xmlns:oai="{OAI_NS}"><oai:header>'
        f"<oai:identifier>oai:test:publications/{uuid}</oai:identifier>"
        f"<oai:datestamp>2026-12-01T00:00:00Z</oai:datestamp>"
        f"<oai:setSpec>publications:year{year}</oai:setSpec></oai:header>"
        f'<oai:metadata><dc:dc xmlns:dc="{DC_NS}">'
        f"<dc:title>T {uuid}</dc:title><dc:type>article</dc:type>"
        f"<dc:publisher>Pure Press</dc:publisher>"
        f"</dc:dc></oai:metadata></oai:record>"
    )


def _land(
    db,
    run,
    source,
    entity_type,
    pk,
    payload,
    *,
    harvested_at=None,
    institution_id=None,
):
    db.add(
        SourceRecord(
            source=source,
            entity_type=entity_type,
            source_pk=str(pk),
            payload=payload,
            publication_year=payload.get("publication_year"),
            content_hash=content_hash(payload),
            harvested_at=harvested_at or datetime.now(UTC),
            harvest_run_id=run.id,
        )
    )
    return run


async def _run(db, source, entity_type, inst=None, **kw):
    kw.setdefault("config_fingerprint", "test")
    run = HarvestRun(
        source=source,
        entity_type=entity_type,
        institution_id=inst.id if inst else None,
        **kw,
    )
    db.add(run)
    await db.flush()
    return run


def _mk_work(db, inst, uuid, run, *, doi=None, issn=None, title=None, year=2021, **kw):
    title = title or f"T {uuid}"
    work = Work(
        institution_id=inst.id,
        pure_uuid=uuid,
        doi_normalized=doi,
        title=title,
        norm_title=title.lower(),
        year=year,
        journal_issn_l=issn,
        first_seen_run=run.id,
        last_seen_run=run.id,
        **kw,
    )
    db.add(work)
    return work


# ── C2: stats stops must not full-replace aggregates ──────────────────────


def _openalex_work(w_id: str, year: int = 2024) -> OpenAlexWork:
    return OpenAlexWork.model_validate(
        {
            "id": f"https://openalex.org/{w_id}",
            "doi": f"https://doi.org/10.{w_id}/x",
            "display_name": f"T {w_id}",
            "publication_year": year,
            "type": "article",
            "open_access": {"oa_status": "gold"},
            "primary_location": {"source": {"id": "https://openalex.org/S1", "display_name": "J"}},
            "cited_by_count": 0,
            "authorships": [],
        }
    )


class _FakeWorksApi:
    def __init__(self, pages, fail_on_page=None):
        self._pages = pages
        self._fail_on_page = fail_on_page
        self.group_by_calls = 0

    async def group_by(self, field, *, filters=None, **kw):
        self.group_by_calls += 1
        if self._fail_on_page is not None:
            raise AssertionError("corresponding group_by ran despite a stopped listing")
        return SimpleNamespace(results=[])

    async def iterate(self, *, on_page=None, failures=None, **kw):
        for no, page in enumerate(self._pages, start=1):
            if on_page is not None:
                await on_page(no, None)
            if self._fail_on_page == no:
                raise RuntimeError("openalex down")
            for item in page:
                yield item


class _FakeClient:
    def __init__(self, pages, fail_on_page=None):
        self.works = _FakeWorksApi(pages, fail_on_page)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _budget_gate(ok_calls: int):
    """First `ok_calls` openalex_budget_ok calls pass, the rest stop."""
    calls = {"n": 0}

    async def _gate(stage, stats=None):
        ok = calls["n"] < ok_calls
        calls["n"] += 1
        return ok

    return _gate


async def _run_stats(db, monkeypatch, inst, pages, *, limit=None, fail_on_page=None, ok_calls=99):
    client = _FakeClient(pages, fail_on_page)
    monkeypatch.setattr(
        "journal_browser.harvest.institution_stats.require_openalex_key", lambda s: "k"
    )
    monkeypatch.setattr(
        "journal_browser.harvest.institution_stats.openalex_budget_ok", _budget_gate(ok_calls)
    )
    monkeypatch.setattr(
        "journal_browser.harvest.institution_stats.OpenAlexClient", lambda **kw: client
    )
    monkeypatch.setattr("journal_browser.harvest.institution_stats.PER_PAGE", 3)
    stats = await harvest_institution_stats(db, inst, limit=limit)
    return stats, client


@requires_db
async def test_stats_budget_stop_marks_run_failed_and_keeps_aggregates(
    db, institution_factory, monkeypatch
):
    """A mid-listing budget stop lands the seen payloads but must not
    full-replace the per-journal and trend aggregates from the partial
    stream, must skip the extra group_by call, and must not close the run
    as a clean completed run."""
    inst = await institution_factory(code="ut", data_window_start=2020)
    inst.openalex_id = "https://openalex.org/I1"
    pages = [[_openalex_work(f"W{i}") for i in range(3)] for _ in range(2)]
    stats, client = await _run_stats(db, monkeypatch, inst, pages, ok_calls=1)
    await db.commit()

    assert stats["openalex_reserve_stop"] == 1
    run = (
        await db.execute(
            select(HarvestRun).where(
                HarvestRun.source == "openalex", HarvestRun.entity_type == "works_stats"
            )
        )
    ).scalar_one()
    assert run.status == "failed"
    assert run.stats["openalex_reserve_stop"] == 1
    # The payloads seen before the stop are stored for the projection.
    stored = await db.scalar(
        select(func.count())
        .select_from(SourceRecord)
        .where(
            SourceRecord.source == "openalex",
            SourceRecord.entity_type == "works_stats",
            SourceRecord.harvest_run_id == run.id,
        )
    )
    assert stored == 3
    # No aggregate full-replace from the partial stream.
    assert (
        await db.scalar(
            select(func.count())
            .select_from(InstitutionWorksStats)
            .where(
                InstitutionWorksStats.institution_id == inst.id,
                InstitutionWorksStats.source == "openalex_institution_filter",
            )
        )
        == 0
    )
    assert (
        await db.scalar(
            select(func.count())
            .select_from(InstitutionTrend)
            .where(InstitutionTrend.institution_id == inst.id)
        )
        == 0
    )
    # The budget died before the extra corresponding-author group_by call.
    assert client.works.group_by_calls == 0


@requires_db
async def test_stats_failed_listing_marks_run_failed_without_aggregates(
    db, institution_factory, monkeypatch
):
    """A listing that dies mid-run closes its harvest_run failed with the
    error named and writes no aggregates."""
    inst = await institution_factory(code="ut", data_window_start=2020)
    inst.openalex_id = "https://openalex.org/I1"
    pages = [[_openalex_work(f"W{i}") for i in range(3)] for _ in range(2)]
    import pytest

    with pytest.raises(RuntimeError, match="openalex down"):
        await _run_stats(db, monkeypatch, inst, pages, fail_on_page=1)
    await db.commit()

    run = (
        await db.execute(
            select(HarvestRun).where(
                HarvestRun.source == "openalex", HarvestRun.entity_type == "works_stats"
            )
        )
    ).scalar_one()
    assert run.status == "failed"
    assert "openalex down" in run.stats["error"]
    assert (
        await db.scalar(
            select(func.count())
            .select_from(InstitutionTrend)
            .where(InstitutionTrend.institution_id == inst.id)
        )
        == 0
    )


@requires_db
async def test_stats_limit_stop_keeps_prior_aggregates(db, institution_factory, monkeypatch):
    """A --limit run is a planned partial: it stores what it saw, closes
    completed with the limit recorded, and leaves the previous aggregate
    rows untouched instead of replacing them from the truncated stream."""
    inst = await institution_factory(code="ut", data_window_start=2020)
    inst.openalex_id = "https://openalex.org/I1"
    db.add(
        InstitutionWorksStats(
            institution_id=inst.id,
            source="openalex_institution_filter",
            issn_l="0000-0001",
            year=2024,
            works_count=99,
            oa_gold=99,
        )
    )
    db.add(InstitutionTrend(institution_id=inst.id, year=2024, works_count=99))
    await db.flush()
    pages = [[_openalex_work(f"W{i}") for i in range(3)] for _ in range(2)]
    stats, _ = await _run_stats(db, monkeypatch, inst, pages, limit=3)
    await db.commit()

    assert stats["limit"] == 3
    journal_rows = (
        (
            await db.execute(
                select(InstitutionWorksStats).where(
                    InstitutionWorksStats.institution_id == inst.id,
                    InstitutionWorksStats.source == "openalex_institution_filter",
                )
            )
        )
        .scalars()
        .all()
    )
    assert [(r.issn_l, r.works_count) for r in journal_rows] == [("0000-0001", 99)]
    trend_rows = (
        (
            await db.execute(
                select(InstitutionTrend).where(InstitutionTrend.institution_id == inst.id)
            )
        )
        .scalars()
        .all()
    )
    assert [(r.year, r.works_count) for r in trend_rows] == [(2024, 99)]


# ── C3: safe weekly window harvest with retirement ────────────────────────


def _oai_fake(sets: dict[str, list[ET.Element]]):
    """_oai_pages stand-in: one page per named set; a set without records
    behaves like noRecordsMatch (yields nothing)."""

    async def fake(base_url, verb, base_params, item_local, pacer):
        records = sets.get(base_params.get("set"), [])
        if records:
            yield records, {"complete_list_size": str(len(records))}

    return fake


async def _seed_absent_works(db, inst, *, window_year: int):
    """Old run + an in-window work it saw (absent from the coming sweep)
    and a pre-window work retirement must never touch."""
    old = await _run(db, "pure", "work", inst)
    _mk_work(db, inst, f"old-{window_year}", old, title=f"Old {window_year}", year=window_year)
    _mk_work(db, inst, "ancient-1965", old, title="Ancient", year=1965)
    await db.flush()
    return old


@requires_db
async def test_full_sweep_retires_only_window_years_absent(db, institution_factory, monkeypatch):
    """A weekly full sweep lists every window year and retires only works
    within the swept years: the imported pre-window corpus survives, a
    work the sweep's years no longer list is retired, and listed works are
    re-stamped. Retirement scope ends at the years actually swept."""
    current_year = date.today().year
    prev_year = current_year - 1
    inst = await institution_factory(
        code="ut", data_window_start=prev_year, pure_oai_base_url="https://pure.example/oai"
    )
    await _seed_absent_works(db, inst, window_year=prev_year)
    monkeypatch.setattr(
        pure_pipeline,
        "_oai_pages",
        _oai_fake(
            {
                f"publications:year{prev_year}": [_oai_record(f"new-{prev_year}", prev_year)],
                f"publications:year{current_year}": [
                    _oai_record(f"new-{current_year}", current_year)
                ],
            }
        ),
    )
    # Small corpus: relax the absent-fraction bound for this test.
    monkeypatch.setattr(pure_pipeline, "RETIRE_MAX_ABSENT_FRACTION", 0.5)
    stats = await harvest_pure_years(db, inst, [prev_year, current_year], full_sweep=True)
    await db.commit()

    assert stats["retired"] == 1
    works = {
        w.pure_uuid: w
        for w in (await db.execute(select(Work).where(Work.institution_id == inst.id))).scalars()
    }
    assert {f"old-{prev_year}", "ancient-1965", f"new-{prev_year}", f"new-{current_year}"} <= set(
        works
    )
    assert works[f"old-{prev_year}"].retired_at is not None
    assert works["ancient-1965"].retired_at is None
    assert works[f"new-{prev_year}"].retired_at is None
    assert works[f"new-{current_year}"].retired_at is None


@requires_db
async def test_full_sweep_refuses_retirement_over_absent_fraction(
    db, institution_factory, monkeypatch
):
    """A sweep whose absent share exceeds the sane bound stamps nothing:
    the listing was truncated or upstream broke, and retirement would
    stamp live works as deleted."""
    current_year = date.today().year
    prev_year = current_year - 1
    inst = await institution_factory(
        code="ut", data_window_start=prev_year, pure_oai_base_url="https://pure.example/oai"
    )
    await _seed_absent_works(db, inst, window_year=prev_year)
    monkeypatch.setattr(
        pure_pipeline,
        "_oai_pages",
        _oai_fake(
            {
                f"publications:year{prev_year}": [_oai_record(f"new-{prev_year}", prev_year)],
                f"publications:year{current_year}": [
                    _oai_record(f"new-{current_year}", current_year)
                ],
            }
        ),
    )
    stats = await harvest_pure_years(db, inst, [prev_year, current_year], full_sweep=True)
    await db.commit()

    assert stats["retired"] == 0
    assert "retire_refused" in stats
    works = {
        w.pure_uuid: w
        for w in (await db.execute(select(Work).where(Work.institution_id == inst.id))).scalars()
    }
    assert works[f"old-{prev_year}"].retired_at is None
    # The sweep's own records still landed.
    assert f"new-{prev_year}" in works


@requires_db
async def test_full_sweep_refuses_when_a_year_with_works_returns_nothing(
    db, institution_factory, monkeypatch
):
    """A year whose listing completes but returns no records while the
    institution holds active works there is not a completed listing:
    retirement is refused (a set rename or endpoint hiccup must not wipe
    that year)."""
    current_year = date.today().year
    prev_year = current_year - 1
    inst = await institution_factory(
        code="ut", data_window_start=prev_year, pure_oai_base_url="https://pure.example/oai"
    )
    await _seed_absent_works(db, inst, window_year=prev_year)
    monkeypatch.setattr(
        pure_pipeline,
        "_oai_pages",
        _oai_fake(
            {f"publications:year{current_year}": [_oai_record(f"new-{current_year}", current_year)]}
        ),
    )
    monkeypatch.setattr(pure_pipeline, "RETIRE_MAX_ABSENT_FRACTION", 0.9)
    stats = await harvest_pure_years(db, inst, [prev_year, current_year], full_sweep=True)
    await db.commit()

    assert stats["retired"] == 0
    assert "retire_refused" in stats
    works = {
        w.pure_uuid: w
        for w in (await db.execute(select(Work).where(Work.institution_id == inst.id))).scalars()
    }
    assert works[f"old-{prev_year}"].retired_at is None


@requires_db
async def test_full_sweep_with_limit_is_rejected(db, institution_factory):
    """A capped sweep is a partial sweep: retirement must refuse it up
    front instead of retiring works the cap never reached."""
    current_year = date.today().year
    prev_year = current_year - 1
    inst = await institution_factory(
        code="ut", data_window_start=prev_year, pure_oai_base_url="https://pure.example/oai"
    )
    import pytest

    with pytest.raises(ValueError, match="limit"):
        await harvest_pure_years(db, inst, [prev_year, current_year], limit=5, full_sweep=True)


@requires_db
async def test_full_sweep_requires_the_whole_window_span(db, institution_factory):
    """Retirement only runs against a sweep that covered every window
    year; a subset (or an out-of-span year) is refused."""
    current_year = date.today().year
    prev_year = current_year - 1
    inst = await institution_factory(
        code="ut", data_window_start=prev_year, pure_oai_base_url="https://pure.example/oai"
    )
    import pytest

    with pytest.raises(ValueError, match="full_sweep requires"):
        await harvest_pure_years(db, inst, [prev_year], full_sweep=True)


# ── E6 (owner A): pure-cerif no longer writes work_pure_authors ───────────


@requires_db
async def test_cerif_stream_record_does_not_write_pure_authors(db, institution_factory):
    """The nightly backfill owns work_pure_authors; the stream pass stores
    the record and backfills cerif fields without touching the edges."""
    from journal_browser.harvest.pure.pipeline import _ingest_oai_record
    from journal_browser.ingest import IngestSession

    inst = await institution_factory(code="ut")
    old = await _run(db, "pure", "work", inst)
    _mk_work(db, inst, "cerif-work", old, title="Cerif work", year=2025)
    ingest = IngestSession(db)
    await ingest.start_run("pure", "work_cerif", "openaire_cris_publications", {})
    record = ET.fromstring(
        f'<oai:record xmlns:oai="{OAI_NS}"><oai:header>'
        f"<oai:identifier>oai:test:publications/cerif-work</oai:identifier>"
        f"<oai:datestamp>2026-12-01T00:00:00Z</oai:datestamp>"
        f"</oai:header><oai:metadata>"
        '<oai_cerif:openaire_cris_publication xmlns:oai_cerif="http://cern.ch/oai_cerif_openaire/">'
        "<oai_cerif:publication>"
        f"<oai_cerif:pid>{'https://pure.example/publications/cerif-work'}</oai_cerif:pid>"
        "<oai_cerif:issn>1234-5679</oai_cerif:issn>"
        "<oai_cerif:authors><oai_cerif:author>"
        "<oai_cerif:person_id>openaire_cris_persons/p-1</oai_cerif:person_id>"
        "</oai_cerif:author></oai_cerif:authors>"
        "</oai_cerif:publication></oai_cerif:openaire_cris_publication>"
        "</oai:metadata></oai:record>"
    )
    assert ingest.run_id is not None
    kind = await _ingest_oai_record(
        ingest,
        record,
        institution_id=inst.id,
        year=2025,
        run_id=ingest.run_id,
        entity_type="work_cerif",
    )
    await db.commit()
    assert kind in {"new", "duplicate"}
    assert (await db.scalar(select(func.count()).select_from(WorkPureAuthor))) == 0


# ── E1: reuse stored OpenAlex work payloads ───────────────────────────────


def _award(funder_id, name=None, award_id=None):
    return {
        "funder_id": f"https://openalex.org/{funder_id}" if funder_id else None,
        "funder_display_name": name,
        "funder_award_id": award_id,
    }


async def _confirm(db, inst, uuid, source_pk):
    db.add(
        WorkIdentity(
            institution_id=inst.id,
            source="openalex",
            source_pk=source_pk,
            work_id=uuid,
            matched_by="doi",
            status="confirmed",
        )
    )
    await db.flush()


class _FakeAwardWork:
    def __init__(self, w_id, awarded):
        self.id = w_id
        self.awards = [_award("F-1", "NWO", "100")] if awarded else []

    def model_dump(self, mode="json"):
        return {"id": self.id, "awards": self.awards}


async def test_work_funders_uses_stored_payload_before_fetching(
    db, institution_factory, monkeypatch
):
    """A stale work whose newest stored OpenAlex payload (either entity
    type) carries awards is served from the store: no GET, rows projected
    from the stored awards. A work without a usable stored payload is
    still fetched."""
    from journal_browser.harvest import work_funders as wfm

    inst = await institution_factory(code="ut")
    run = await _run(db, "pure", "work", inst)
    _mk_work(db, inst, "w-stored", run, doi="10.0.0/stored", title="w-stored", year=2025)
    _mk_work(db, inst, "w-fetch", run, doi="10.0.0/fetch", title="w-fetch", year=2025)
    await _confirm(db, inst, "w-stored", "W-S")
    stored_run = await _run(db, "openalex", "works_stats", inst)
    _land(
        db,
        stored_run,
        "openalex",
        "works_stats",
        "W-S",
        {
            "id": "https://openalex.org/W-S",
            "awards": [_award("F-9", "Stored Funder", "42")],
            "primary_location": {"source": {"id": "https://openalex.org/S1"}},
        },
    )
    await db.commit()

    fetched: list[str] = []

    async def _fake_fetch(client, dois, stats=None):
        fetched.extend(dois)
        return {doi: _FakeAwardWork("W-F", doi == "10.0.0/fetch") for doi in dois}, set(), None

    class _NoClient:
        def __init__(self, *a, **k): ...

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(wfm, "fetch_works_by_doi", _fake_fetch)
    monkeypatch.setattr(wfm, "OpenAlexClient", _NoClient)
    stats = await harvest_work_funders(db, ttl_days=30)
    await db.commit()

    assert fetched == ["10.0.0/fetch"]
    assert stats["stored_reused"] == 1
    rows = {r.pure_uuid: r for r in (await db.execute(select(WorkFunder))).scalars()}
    assert rows["w-stored"].funder_openalex_id == "F-9"
    assert rows["w-fetch"].funder_openalex_id == "F-1"
    stamps = dict((await db.execute(select(Work.pure_uuid, Work.funders_checked_at))).all())
    assert stamps["w-stored"] is not None and stamps["w-fetch"] is not None


async def test_work_funders_fetches_when_stored_payload_is_stale(
    db, institution_factory, monkeypatch
):
    """A stored payload older than the TTL is stale: the work is fetched
    again instead of living on old awards."""
    from journal_browser.harvest import work_funders as wfm

    inst = await institution_factory(code="ut")
    run = await _run(db, "pure", "work", inst)
    _mk_work(db, inst, "w-old", run, doi="10.0.0/old", title="w-old", year=2025)
    await _confirm(db, inst, "w-old", "W-O")
    stored_run = await _run(db, "openalex", "works_stats", inst)
    _land(
        db,
        stored_run,
        "openalex",
        "works_stats",
        "W-O",
        {"id": "https://openalex.org/W-O", "awards": [_award("F-OLD", "Old", "1")]},
        harvested_at=datetime.now(UTC) - timedelta(days=60),
    )
    await db.commit()

    fetched: list[str] = []

    async def _fake_fetch(client, dois, stats=None):
        fetched.extend(dois)
        return {doi: _FakeAwardWork("W-N", True) for doi in dois}, set(), None

    monkeypatch.setattr(wfm, "fetch_works_by_doi", _fake_fetch)
    stats = await harvest_work_funders(db, ttl_days=30)
    await db.commit()

    assert fetched == ["10.0.0/old"]
    assert stats["stored_reused"] == 0
    assert (
        await db.execute(
            select(WorkFunder.funder_openalex_id).where(WorkFunder.pure_uuid == "w-old")
        )
    ).scalar_one() == "F-1"


def _enrich_payload(doi: str, w_id: str) -> dict:
    return {
        "id": f"https://openalex.org/{w_id}",
        "doi": f"https://doi.org/{doi}",
        "display_name": f"Stored {w_id}",
        "publication_year": 2024,
        "type": "article",
        "open_access": {"oa_status": "gold"},
        "primary_location": {
            "source": {
                "id": "https://openalex.org/S-J",
                "issn_l": "1111-2223",
                "display_name": "Stored Journal",
                "type": "journal",
            }
        },
        "authorships": [],
        "cited_by_count": 0,
    }


class _NoHttpClient:
    """Fails the test the moment enrich would make an HTTP request."""

    def __init__(self, **kw): ...

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def request(self, method, path):
        raise AssertionError(f"unexpected OpenAlex GET {path}")


async def test_enrich_reuses_stored_payload_without_fetch(db, institution_factory, monkeypatch):
    """A journal-less work whose confirmed identity has a fresh stored
    payload (works_stats listing) is enriched from the store: no GET, no
    duplicate payload stored, identity confirmed, journal resolved."""
    inst = await institution_factory(code="ut")
    run = await _run(db, "pure", "work", inst)
    _mk_work(db, inst, "w-enrich", run, doi="10.0.0/enrich", title="w-enrich", year=2024)
    await _confirm(db, inst, "w-enrich", "W-E")
    stats_run = await _run(db, "openalex", "works_stats", inst)
    _land(
        db,
        stats_run,
        "openalex",
        "works_stats",
        "W-E",
        _enrich_payload("10.0.0/enrich", "W-E"),
    )
    db.add(journal_factory("1111-2223"))
    await db.commit()

    monkeypatch.setattr(bf_openalex, "OpenAlexClient", _NoHttpClient)
    before = await db.scalar(
        select(func.count())
        .select_from(SourceRecord)
        .where(SourceRecord.source == "openalex", SourceRecord.entity_type == "work")
    )
    stats = await enrich_openalex(db, inst.id)
    await db.commit()

    assert stats["stored_reused"] == 1
    work = (await db.execute(select(Work).where(Work.pure_uuid == "w-enrich"))).scalar_one()
    assert work.journal_issn_l == "1111-2223"
    assert work.oa_status == "gold"
    # No new (openalex, work) copy stored for a reused payload: the count
    # is unchanged (earlier tests in the session may already hold copies).
    assert (
        await db.scalar(
            select(func.count())
            .select_from(SourceRecord)
            .where(SourceRecord.source == "openalex", SourceRecord.entity_type == "work")
        )
        == before
    ), list(
        (
            await db.execute(
                select(SourceRecord.source_pk, SourceRecord.harvest_run_id).where(
                    SourceRecord.source == "openalex", SourceRecord.entity_type == "work"
                )
            )
        ).all()
    )


async def test_enrich_fetches_when_stored_payload_is_stale(db, institution_factory, monkeypatch):
    """A payload older than the reuse window does not answer: enrich GETs
    and stores the fresh answer as usual."""
    inst = await institution_factory(code="ut")
    run = await _run(db, "pure", "work", inst)
    _mk_work(db, inst, "w-enrich2", run, doi="10.0.0/enrich2", title="w-enrich2", year=2024)
    await _confirm(db, inst, "w-enrich2", "W-E2")
    stats_run = await _run(db, "openalex", "works_stats", inst)
    _land(
        db,
        stats_run,
        "openalex",
        "works_stats",
        "W-E2",
        _enrich_payload("10.0.0/enrich2", "W-E2"),
        harvested_at=datetime.now(UTC) - timedelta(days=30),
    )
    db.add(journal_factory("1111-2223"))
    await db.commit()

    class _FakeClient(_NoHttpClient):
        async def request(self, method, path):
            return SimpleNamespace(
                headers={},
                request=None,
                json=lambda: _enrich_payload("10.0.0/enrich2", "W-E2b"),
            )

    monkeypatch.setattr(bf_openalex, "OpenAlexClient", _FakeClient)
    stats = await enrich_openalex(db, inst.id)
    await db.commit()

    assert stats["stored_reused"] == 0
    assert stats["matched"] == 1
    work = (await db.execute(select(Work).where(Work.pure_uuid == "w-enrich2"))).scalar_one()
    assert work.journal_issn_l == "1111-2223"


@requires_db
async def test_work_partners_read_both_entity_types(db, institution_factory):
    """Partner derivation reads the newest stored payload per W-id across
    both entity types: a work whose only payload is the weekly works_stats
    listing still yields its partners."""
    inst = await institution_factory(code="ut")
    run = await _run(db, "pure", "work", inst)
    _mk_work(db, inst, "w-partner", run, title="w-partner", year=2024)
    await _confirm(db, inst, "w-partner", "W-P")
    stats_run = await _run(db, "openalex", "works_stats", inst)
    _land(
        db,
        stats_run,
        "openalex",
        "works_stats",
        "W-P",
        {
            "id": "https://openalex.org/W-P",
            "authorships": [
                {
                    "author": {"id": "https://openalex.org/A1", "display_name": "A One"},
                    "institutions": [
                        {
                            "id": "https://openalex.org/I2",
                            "ror": "https://ror.org/01x111111",
                            "display_name": "Partner University",
                            "type": "education",
                            "country_code": "DE",
                            "lineage": [],
                        }
                    ],
                }
            ],
        },
    )
    await db.commit()

    await derive_work_partners(db)
    await db.commit()
    partners = (
        (await db.execute(select(WorkPartner).where(WorkPartner.work_pure_uuid == "w-partner")))
        .scalars()
        .all()
    )
    assert [p.partner_ror for p in partners] == ["01x111111"]


# ── O1/O2: harvest_runs and the cache epoch ───────────────────────────────


@requires_db
async def test_derive_work_partners_records_run_and_bumps_epoch(db, institution_factory):
    await institution_factory(code="ut")
    before = await cache_epoch(db)
    stats = await derive_work_partners(db)
    await db.commit()
    run = (
        await db.execute(select(HarvestRun).where(HarvestRun.source == "work_partners"))
    ).scalar_one()
    assert run.status == "completed"
    assert run.entity_type == "partners"
    assert run.finished_at is not None
    assert stats["works"] >= 0
    after = await cache_epoch(db)
    assert after is not None and (before is None or after != before)


@requires_db
async def test_rebuild_openalex_works_bumps_cache_epoch(db, institution_factory):
    """build_openalex_works writes served rows (works.oa_status fold-back,
    journal language, pure_canon stats), so it must advance the cache
    epoch like every other serving-affecting stage."""
    inst = await institution_factory(code="ut")
    run = await _run(db, "openalex", "works_stats", inst)
    _land(
        db,
        run,
        "openalex",
        "works_stats",
        "W-X",
        {
            "id": "https://openalex.org/W-X",
            "doi": "https://doi.org/10.0.0/x",
            "display_name": "W X",
            "publication_year": 2024,
            "type": "article",
            "open_access": {"oa_status": "gold"},
            "primary_location": {"source": {"id": "https://openalex.org/S1"}},
            "authorships": [],
            "cited_by_count": 0,
        },
    )
    await db.commit()
    before = await cache_epoch(db)
    stats = await rebuild_openalex_works(db, inst)
    assert stats["works"] == 1
    after = await cache_epoch(db)
    assert after is not None and (before is None or after != before)


@requires_db
async def test_bump_cache_epoch_helper_exists(db):
    """Guard for the epoch helpers these tests lean on."""
    await bump_cache_epoch(db)
    assert await cache_epoch(db) is not None


@requires_db
async def test_rebuild_openalex_works_stamps_graph_v12_empty_parent_works(db, institution_factory):
    """Graph v12 payloads carry an explicit empty ``parent_works: []`` list;
    the projection must stamp ``parts_checked_at`` so backfill_parts skips them."""
    inst = await institution_factory(code="ut")
    run = await _run(db, "openalex", "works_stats", inst)
    _land(
        db,
        run,
        "openalex",
        "works_stats",
        "W-V12",
        {
            "id": "https://openalex.org/W-V12",
            "doi": "https://doi.org/10.0.0/v12",
            "display_name": "V12 Work",
            "publication_year": 2024,
            "type": "article",
            "open_access": {"oa_status": "gold"},
            "primary_location": {"source": {"id": "https://openalex.org/S1"}},
            "authorships": [],
            "parent_works": [],
            "cited_by_count": 0,
        },
    )
    _land(
        db,
        run,
        "openalex",
        "works_stats",
        "W-LEGACY",
        {
            "id": "https://openalex.org/W-LEGACY",
            "doi": "https://doi.org/10.0.0/legacy",
            "display_name": "Legacy Work",
            "publication_year": 2024,
            "type": "article",
            "open_access": {"oa_status": "gold"},
            "primary_location": {"source": {"id": "https://openalex.org/S1"}},
            "authorships": [],
            "cited_by_count": 0,
        },
    )
    await db.commit()
    await rebuild_openalex_works(db, inst)
    rows = {
        r.w_id: r
        for r in (
            await db.execute(
                select(OpenalexWorkRow).where(OpenalexWorkRow.institution_id == inst.id)
            )
        ).scalars()
    }
    assert rows["W-V12"].parts_checked_at is not None
    assert rows["W-LEGACY"].parts_checked_at is None
