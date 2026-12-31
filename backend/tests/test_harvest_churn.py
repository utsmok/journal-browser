"""Change-guard and skip gates in the J2 harvest stages (register E2-E5,
E9, E10): unchanged input must not rewrite rows or re-download files,
changed input must still update, and skipped runs still close as
completed harvest_runs rows."""

import io
import json
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
from bibliofabric.doaj import DoajClient, DoajSettings
from bibliofabric.jct import JctClient, JctSettings
from bibliofabric.openapc import RELEASE_FILES, OpenapcRelease
from sqlalchemy import func, select, update

from conftest import journal_factory, requires_db
from journal_browser.config import reset_settings_cache
from journal_browser.harvest import issn_portal, jct
from journal_browser.harvest import openapc as openapc_mod
from journal_browser.harvest.doaj import harvest_doaj
from journal_browser.harvest.follow import latest_seq, pause, set_watermark
from journal_browser.harvest.openalex_journals import _upsert_journal_page
from journal_browser.ingest import IngestSession
from journal_browser.models import (
    DealJournal,
    DoajWithdrawal,
    HarvestRun,
    IssnMap,
    Journal,
    RawFile,
)

FIXTURES = Path(__file__).parent / "fixtures"

DOAJ_CSV_URL = "https://doaj.org/csv"


# ── E2: DOAJ change-guarded writes ────────────────────────────────────────


def _serve_doaj(monkeypatch, counter: Counter, csv: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == DOAJ_CSV_URL
        counter["csv_gets"] += 1
        return httpx.Response(200, content=csv.encode())

    client = DoajClient(
        DoajSettings(timeout=120.0, max_retries=2, follow_redirects=True),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr("journal_browser.harvest.doaj._doaj_client", lambda: client)


@requires_db
async def test_doaj_rerun_unchanged_csv_writes_nothing(db, monkeypatch):
    """A second run over the same CSV matches every journal but rewrites
    none: doaj_harvested_at stays at the first run's stamp (venue-fusion
    then keeps skipping these rows). A changed APC value rewrites and
    re-stamps."""
    db.add_all(
        [
            journal_factory("1569-8432", is_oa=True),
            journal_factory("0303-2434", is_oa=True, issns=["0303-2434", "1569-8432"]),
            journal_factory("9999-9991", is_oa=True),
            journal_factory("3333-3339"),
        ]
    )
    await db.commit()
    payload = json.loads((FIXTURES / "doaj_page.json").read_text())
    counter: Counter = Counter()
    _serve_doaj(monkeypatch, counter, payload["csv"])
    stats = await harvest_doaj(db)
    assert stats["journals_matched"] == 2 and stats["journals_changed"] == 2
    assert stats["records_stored"] == 2  # one stored DOAJ record per matched journal

    async def _rows():
        # expire_on_commit=False: the identity map would keep run-1 values
        db.expire_all()
        return {j.issn_l: j for j in (await db.execute(select(Journal))).scalars()}

    first = await _rows()
    stamp_a, stamp_b = first["1569-8432"].doaj_harvested_at, first["0303-2434"].doaj_harvested_at
    assert stamp_a is not None

    # Same CSV again: matched, but zero row versions.
    _serve_doaj(monkeypatch, counter, payload["csv"])
    stats = await harvest_doaj(db)
    assert stats["journals_matched"] == 2 and stats["journals_changed"] == 0
    assert stats["records_stored"] == 0  # the same CSV stores no new record version
    second = await _rows()
    assert second["1569-8432"].doaj_harvested_at == stamp_a
    assert second["0303-2434"].doaj_harvested_at == stamp_b
    assert second["9999-9991"].doaj_in_doaj is False  # stays, no re-stamp
    assert second["9999-9991"].doaj_harvested_at is None

    # Changed CSV: both matched journals carry the changed value now.
    _serve_doaj(monkeypatch, counter, payload["csv"].replace("3610 USD", "4000 USD"))
    stats = await harvest_doaj(db)
    assert stats["journals_changed"] == 2
    third = await _rows()
    assert third["1569-8432"].doaj_apc_max == 4000.0
    assert third["1569-8432"].doaj_harvested_at > stamp_a
    stamp_c = third["1569-8432"].doaj_harvested_at

    # A change only the stored record carries (the publisher) stores a new
    # record version and re-stamps the journal, so venue fusion picks it up.
    _serve_doaj(
        monkeypatch,
        counter,
        payload["csv"].replace("3610 USD", "4000 USD").replace("Elsevier", "Elsevier Ltd"),
    )
    stats = await harvest_doaj(db)
    assert (stats["journals_changed"], stats["records_stored"]) == (0, 2)
    fourth = await _rows()
    assert fourth["1569-8432"].doaj_harvested_at > stamp_c


# ── E2: OpenAlex journals page upsert change guard ────────────────────────


@requires_db
async def test_journal_page_upsert_unchanged_payload_skips_row(db):
    """The same page twice: the second pass advances only the checked-at
    stamp (openalex_payload_at feeds the stale-slice queue); harvested_at
    and ingest_seq stay so venue-fusion and the followers see no change.
    A changed title rewrites the row and bumps both stamps."""
    page = json.loads((FIXTURES / "openalex_source_page.json").read_text())["page"]
    assert await _upsert_journal_page(db, page) == 2
    await db.commit()

    async def _rows():
        # expire_on_commit=False: the identity map would keep run-1 values
        db.expire_all()
        return {j.issn_l: j for j in (await db.execute(select(Journal))).scalars()}

    first = await _rows()
    before = {
        issn_l: (row.harvested_at, row.ingest_seq, row.openalex_payload_at)
        for issn_l, row in first.items()
    }

    assert await _upsert_journal_page(db, page) == 2
    await db.commit()
    second = await _rows()
    for issn_l, row in second.items():
        harvested, seq, payload_at = before[issn_l]
        assert row.harvested_at == harvested
        assert row.ingest_seq == seq
        assert row.openalex_payload_at > payload_at

    changed = json.loads(json.dumps(page))
    # Both fixture payloads share the issn_l (the page memo keeps the
    # last one), so the change must land in the surviving payload.
    changed[1]["display_name"] = "Renamed"
    assert await _upsert_journal_page(db, changed) == 2
    await db.commit()
    third = await _rows()
    renamed_l = changed[1]["issn_l"]
    assert third[renamed_l].title == "Renamed"
    assert third[renamed_l].harvested_at > before[renamed_l][0]
    assert third[renamed_l].ingest_seq > before[renamed_l][1]


# ── E3: OpenAPC release gate ──────────────────────────────────────────────

APC_CSV = "\n".join(
    ["institution,period,euro,doi,issn,issn_l", "TU Delft,2021,900,10.1/ag1,1432-7643,1432-7643"]
)
CONTRACTS_CSV = "\n".join(["group_id,contract_name", "g1,Springer Compact"])


def _release_zip(euro: str = "1500") -> bytes:
    """A release archive; the euro column changes with the release so a
    new release also lands new content-addressed files."""
    ta_csv = "\n".join(
        [
            "institution,period,euro,doi,issn_l,group_id,agreement,is_hybrid",
            f"University of Twente,2020,{euro},10.1/tw1,1432-7643,g1,,True",
        ]
    )
    bodies = {
        "apc_de": APC_CSV.encode(),
        "transformative_agreements": ta_csv.encode(),
        "contracts": CONTRACTS_CSV.encode(),
        "additional_costs": b"",
        "bpc": b"",
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for entity, member in RELEASE_FILES.items():
            bundle.writestr(f"OpenAPC-openapc-de-test/data/{member}", bodies[entity])
    return buffer.getvalue()


RELEASES = {
    "v5.17.2-1-0": OpenapcRelease(record_id=25017716, version="v5.17.2-1-0"),
    "v5.18.0-1-0": OpenapcRelease(record_id=25017717, version="v5.18.0-1-0"),
}


class _StubOpenapcClient:
    """Offline OpenAPC client: resolves a version from a canned map and
    counts archive downloads."""

    downloads = 0
    #: The archive content; a bumped release writes different bytes.
    euro = "1500"

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.releases = self
        self.files = self

    async def resolve(
        self, *, version: str | None = None, record_id: int | str | None = None
    ) -> OpenapcRelease:
        assert version is not None
        return RELEASES[version]

    async def download_archive(self, release: OpenapcRelease, dest) -> Path:
        _StubOpenapcClient.downloads += 1
        Path(dest).write_bytes(_release_zip(euro=self.euro))
        return Path(dest)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info: object):
        return None


@requires_db
async def test_openapc_unchanged_release_skips_download_and_rebuild(db, monkeypatch, tmp_path):
    """The second run over a landed release downloads nothing and skips
    the aggregate/evidence rebuild, but the run itself still closes as
    completed; a bumped pin re-downloads and rebuilds."""
    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    reset_settings_cache()
    monkeypatch.setattr(openapc_mod, "OpenapcClient", _StubOpenapcClient)
    try:
        ingest = IngestSession(db)
        await ingest.start_run("openapc", "apc_row", "all", {})
        stats = await openapc_mod._body(ingest, None)
        await ingest.finish_run("completed", stats)
        assert stats["files_new"] == 5
        assert stats["aggregate_rows"] > 0
        assert _StubOpenapcClient.downloads == 1

        ingest = IngestSession(db)
        await ingest.start_run("openapc", "apc_row", "all", {})
        stats = await openapc_mod._body(ingest, None)
        await ingest.finish_run("completed", stats)
        assert stats["files_skipped"] == 5
        assert stats["unchanged_release"] is True
        assert "aggregate_rows" not in stats  # rebuild skipped
        assert _StubOpenapcClient.downloads == 1  # no second download

        # A bumped pin means a new Zenodo record (and new content):
        # download + rebuild again.
        monkeypatch.setattr(openapc_mod, "RELEASE_PIN", "v5.18.0-1-0")
        _StubOpenapcClient.euro = "1750"
        ingest = IngestSession(db)
        await ingest.start_run("openapc", "apc_row", "all", {})
        stats = await openapc_mod._body(ingest, None)
        await ingest.finish_run("completed", stats)
        # Only the changed CSV member lands anew; the other four are the
        # same bytes behind content-addressed paths.
        assert stats["files_new"] == 1
        assert stats["aggregate_rows"] > 0
        assert _StubOpenapcClient.downloads == 2
        landed = (
            await db.execute(
                select(func.count()).select_from(RawFile).where(RawFile.source == "openapc")
            )
        ).scalar_one()
        # 5 from the first release + the one changed member; the four
        # unchanged members dedupe on (source, entity, pk, content_hash).
        assert landed == 6
    finally:
        reset_settings_cache()


@requires_db
async def test_openapc_failed_first_run_does_not_skip_rebuild(db, monkeypatch, tmp_path):
    """If the five CSVs landed during a run that failed before finishing,
    the next run over the same release must not skip normalization."""
    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    reset_settings_cache()
    monkeypatch.setattr(openapc_mod, "OpenapcClient", _StubOpenapcClient)
    monkeypatch.setattr(_StubOpenapcClient, "downloads", 0)
    monkeypatch.setattr(_StubOpenapcClient, "euro", "1500")
    try:
        ingest = IngestSession(db)
        await ingest.start_run("openapc", "apc_row", "all", {})
        await openapc_mod._body(ingest, None)
        await ingest.finish_run("failed", {"error": "boom during normalization"})

        ingest = IngestSession(db)
        await ingest.start_run("openapc", "apc_row", "all", {})
        stats = await openapc_mod._body(ingest, None)
        await ingest.finish_run("completed", stats)
        assert stats["files_known"] == 5
        assert "unchanged_release" not in stats
        assert stats["aggregate_rows"] > 0
    finally:
        reset_settings_cache()


# ── E4: JCT index-fingerprint gate ────────────────────────────────────────

_SHEET_HEADER = (
    "Journal Name,ISSN (Print),ISSN (Online),Journal First Seen,Journal Last Seen,"
    "Institution Name,ROR ID,Institution First Seen,Institution Last Seen"
)


def _sheet_row(journal: str, issn_p: str, issn_o: str, institution: str, ror: str) -> str:
    seen = "2025-01-01"
    return f"{journal},{issn_p},{issn_o},{seen},2026-01-01,{institution},{ror},{seen},2026-01-01"


@requires_db
async def test_jct_unchanged_index_rows_skip_sheets(db, monkeypatch, tmp_path):
    """A rerun whose index rows are unchanged fetches no sheet at all; a
    row whose Last Reviewed moved is fetched again."""
    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    reset_settings_cache()
    aaa_url = "https://sheets.test/aaa.csv"
    bbb_url = "https://sheets.test/bbb.csv"
    index_csv = "\n".join(
        [
            "ESAC ID,Relationship,End Date,C/A Only,Data URL,Last Reviewed",
            f"aaa2026test,,2027-12-31,yes,{aaa_url},2026-06-01",
            f"bbb2025test,,2026-12-31,no,{bbb_url},2026-05-01",
            "",
        ]
    )
    sheet_hits: Counter = Counter()
    current_index = [index_csv]

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == jct.INDEX_URL:
            return httpx.Response(200, text=current_index[0])
        sheet_hits[url] += 1
        body = "\n".join(
            [
                _SHEET_HEADER,
                _sheet_row(
                    "Journal A", "0001-0001", "1001-100X", "TU Delft", "https://ror.org/02e2c7k09"
                ),
                "",
            ]
        )
        return httpx.Response(200, text=body)

    def factory() -> JctClient:
        return JctClient(
            settings=JctSettings(max_requests_per_second=10_000, max_retries=0),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )

    monkeypatch.setattr(jct, "_build_client", factory)

    stats = await jct.main(db)
    assert stats["agreements"] == 2 and stats["agreements_skipped"] == 0
    assert sheet_hits[aaa_url] == 1 and sheet_hits[bbb_url] == 1

    # Same index: both sheets skipped, no sheet request fires.
    stats = await jct.main(db)
    assert stats["agreements"] == 0 and stats["agreements_skipped"] == 2
    assert sheet_hits[aaa_url] == 1 and sheet_hits[bbb_url] == 1

    # One index row moved: that sheet is fetched again, the other not.
    current_index[0] = index_csv.replace(
        "aaa2026test,,2027-12-31,yes", "aaa2026test,,2028-12-31,yes"
    )
    stats = await jct.main(db)
    assert stats["agreements"] == 1 and stats["agreements_skipped"] == 1
    assert sheet_hits[aaa_url] == 2 and sheet_hits[bbb_url] == 1


# ── E5: DOAJ withdrawals frozen-workbook skip ─────────────────────────────


def _historical_workbook() -> bytes:
    """A minimal frozen change log: one withdrawal on the Withdrawn tab."""
    import openpyxl

    from websources.doaj_changelog.client import WITHDRAWN_TAB

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = WITHDRAWN_TAB
    sheet.append(["Frozen historical withdrawals"])
    sheet.append(["Journal Title", "ISSN", "Date Removed", "Reason"])
    sheet.append(["Old Journal", "1111-1111", date(2019, 5, 1), "Ceased publishing"])
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


class _StubDownloadClient:
    """Serves canned bytes for download_to_landing; counts URL hits."""

    def __init__(self, bodies: dict[str, bytes], hits: Counter) -> None:
        self._bodies = bodies
        self.hits = hits

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def download(self, url: str, dest, headers=None):
        from pathlib import Path as _P

        self.hits[str(url)] += 1
        _P(dest).write_bytes(self._bodies[str(url)])
        return _P(dest)


@requires_db
async def test_doaj_withdrawals_skip_frozen_workbook_and_reload(db, monkeypatch, tmp_path):
    """Run 1 downloads both workbooks and rebuilds. Run 2 re-downloads
    only the live change log (the frozen workbook is reused from the
    landing store) and skips the delete+rebuild because the bytes are
    unchanged — while still closing a completed run."""
    import jobs.load_doaj_withdrawals as loader

    from websources.doaj_changelog.client import HISTORICAL_REF, REF

    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    reset_settings_cache()
    # Distinct bytes for the two workbooks: store_raw_file lands
    # content-addressed, identical bytes would share one path.
    current = (FIXTURES / "websources" / "doaj_changelog" / "changelog.xlsx").read_bytes()
    historical = _historical_workbook()
    hits: Counter = Counter()
    stub = _StubDownloadClient({REF.url: current, HISTORICAL_REF.url: historical}, hits)
    monkeypatch.setattr("journal_browser.harvest.common._download_client", lambda **kwargs: stub)

    stats1 = await loader.main()
    assert stats1["reload"] is True and stats1["files_new"] == 2
    count = (await db.execute(select(func.count()).select_from(DoajWithdrawal))).scalar_one()
    assert count == 3  # fixture's two unique rows + the historical one

    stats2 = await loader.main()
    assert stats2["reload"] is False and stats2["withdrawals"] == 3
    assert stats2["files_new"] == 0 and stats2["files_known"] == 2
    assert hits[HISTORICAL_REF.url] == 1  # frozen workbook: never re-downloaded
    assert hits[REF.url] == 2  # the live log is fetched each run

    # The skipped run keeps the table trusted: run 3 skips again instead
    # of alternating skip/rebuild every week.
    stats3 = await loader.main()
    assert stats3["reload"] is False and stats3["withdrawals"] == 3
    assert hits[REF.url] == 3 and hits[HISTORICAL_REF.url] == 1
    runs = (
        (await db.execute(select(HarvestRun).where(HarvestRun.source == "doaj-withdrawals")))
        .scalars()
        .all()
    )
    assert [run.status for run in runs] == ["completed", "completed", "completed"]


@requires_db
async def test_doaj_withdrawals_records_drop_telemetry_and_rebuilds_on_parser_bump(
    db, monkeypatch, tmp_path, caplog
):
    """Reload runs persist skipped_rows, skipped_by_reason, and parser_version
    in HarvestState.stats and emit warning logs; bumping PARSER_VERSION forces
    a rebuild even when both workbooks are byte-identical."""
    import logging

    import jobs.load_doaj_withdrawals as loader
    import openpyxl

    from journal_browser.models import HarvestState
    from websources.doaj_changelog.client import HISTORICAL_REF, REF, WITHDRAWN_TAB

    monkeypatch.setenv("JB_LANDING_DIR", str(tmp_path))
    reset_settings_cache()

    book = openpyxl.Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = WITHDRAWN_TAB
    sheet.append(["Frozen historical withdrawals"])
    sheet.append(["Journal Title", "ISSN", "Date Removed", "Reason"])
    sheet.append(["Multi Journal", "1927-5986, 1927-5994", "Q1, 2014", "Ceased publishing"])
    sheet.append(["Blank Journal", None, date(2020, 1, 1), "Ceased publishing"])
    sheet.append(["Truncated Journal", "1925-542", date(2015, 10, 23), "Ceased publishing"])
    buffer = io.BytesIO()
    book.save(buffer)
    historical = buffer.getvalue()

    current = (FIXTURES / "websources" / "doaj_changelog" / "changelog.xlsx").read_bytes()
    hits: Counter = Counter()
    stub = _StubDownloadClient({REF.url: current, HISTORICAL_REF.url: historical}, hits)
    monkeypatch.setattr("journal_browser.harvest.common._download_client", lambda **kwargs: stub)

    with caplog.at_level(logging.WARNING, logger="jobs.load_doaj_withdrawals"):
        stats1 = await loader.main()

    assert stats1["reload"] is True
    assert stats1["parser_version"] == loader.PARSER_VERSION
    assert stats1["skipped_rows"] == 4  # 2 from historical + 2 bad rows from fixture
    assert stats1["skipped_by_reason"] == {
        "blank_issn": 1,
        "malformed_issn": 2,
        "unparsed_date": 1,
    }
    assert any("skipped" in rec.message and "historical" in rec.message for rec in caplog.records)

    state = await db.scalar(
        select(HarvestState).where(
            HarvestState.source == "doaj-withdrawals",
            HarvestState.entity_type == "workbook",
            HarvestState.filter_set == "load_doaj_withdrawals",
            HarvestState.institution_id.is_(None),
        )
    )
    assert state is not None and state.stats is not None
    assert state.stats["skipped_rows"] == 4
    assert state.stats["skipped_by_reason"] == {
        "blank_issn": 1,
        "malformed_issn": 2,
        "unparsed_date": 1,
    }
    assert state.stats["parser_version"] == loader.PARSER_VERSION

    # Same workbook bytes and same PARSER_VERSION -> skip rebuild.
    stats2 = await loader.main()
    assert stats2["reload"] is False
    assert stats2["parser_version"] == loader.PARSER_VERSION

    # Bumping PARSER_VERSION forces a rebuild even with byte-identical workbooks.
    bumped_version = loader.PARSER_VERSION + 1
    monkeypatch.setattr(loader, "PARSER_VERSION", bumped_version)
    stats3 = await loader.main()
    assert stats3["reload"] is True
    assert stats3["parser_version"] == bumped_version
    assert stats3["skipped_rows"] == 4
    assert hits[HISTORICAL_REF.url] == 1  # still reused from landing store


# ── E9: resume_paused follower gating ─────────────────────────────────────


@requires_db
async def test_resume_paused_runs_no_followers_without_pending_journals(db, monkeypatch):
    """A paused stage that adds no journal rows leaves every follower
    watermark current: none of the follower jobs runs."""
    import jobs.resume_paused as rp

    ran: list[tuple[str, tuple[str, ...]]] = []

    async def fake_run(step: str, command: list[str]) -> bool:
        ran.append((step, tuple(command)))
        return True

    monkeypatch.setattr(rp, "run", fake_run)
    await pause(db, "journals", ["jobs/harvest_journals.py", "--sweep-all"])
    await db.commit()

    rc = await rp.main()
    assert rc == 0
    # The paused stage itself runs; no follower job does (fresh watermarks,
    # no pending journals), while the universe sweep may follow.
    assert ("journals", ("jobs/harvest_journals.py", "--sweep-all")) in ran
    follower_jobs = {command[0] for command, _ in rp.FOLLOWER_COMMANDS}
    assert not any(command[0] in follower_jobs for _, command in ran)


@requires_db
async def test_needed_followers_tracks_pending_stamps(db):
    """needed_followers returns exactly the followers whose watermark lags
    the newest journals.ingest_seq stamp."""
    import jobs.resume_paused as rp

    db.add(journal_factory("1000-0042", ingest_seq=41))
    await db.commit()
    for _, step in rp.FOLLOWER_COMMANDS:
        await set_watermark(db, step, await latest_seq(db))
    await db.commit()
    assert await rp.needed_followers(db) == []

    await db.execute(update(Journal).values(ingest_seq=Journal.ingest_seq + 1))
    await db.commit()
    pending = await rp.needed_followers(db)
    assert [command[0] for command in pending] == [
        "jobs/ingest_scimagojr.py",
        "jobs/backfill_flags.py",
        "jobs/harvest_doaj.py",
        "jobs/harvest_ltwa_abbrevs.py",
        "jobs/embed_journals.py",
    ]


# ── E10: ISSN Portal stored-history reuse ─────────────────────────────────


class _CountingIssnClient:
    """records.get / issn_l.get over dicts; counts every records.get."""

    gets = 0

    def __init__(self, records, clusters=None):
        self._records = records
        self._clusters = clusters or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def _resource(self, table):
        async def get(key):
            _CountingIssnClient.gets += 1
            if key not in table:
                raise issn_portal.NotFoundError("404")
            return table[key]

        return SimpleNamespace(get=get)

    @property
    def records(self):
        return self._resource(self._records)

    @property
    def issn_l(self):
        return self._resource(self._clusters)


def _record(issn_l=None):
    return SimpleNamespace(
        cancelled_in_favor_of=[],
        identified_by=SimpleNamespace(status=None),
        issn_l=issn_l,
        raw={"id": issn_l or "none"},
    )


async def _seed_flagged(db, issn: str) -> None:
    from journal_browser.models import Deal

    deal = Deal(esac_id=f"cur_{issn}", status="current")
    db.add(deal)
    await db.flush()
    db.add(
        DealJournal(
            deal_id=deal.id,
            issn=issn,
            issn_l=None,
            source="jct",
            needs_curation=True,
            needs_curation_reason="issn could not be resolved to ISSN-L",
        )
    )
    await db.commit()


UNKNOWN = "2000-1001"  # Portal 404
NOJOURNAL = "2000-1002"  # Portal knows it, corpus does not (maps to 1000-9002)


@requires_db
async def test_portal_reuses_stored_answers_without_requests(db, monkeypatch):
    """Run 1 probes both ISSNs. Run 2 asks the Portal nothing: the 404
    verdict and the stored node answer the pool locally, and the
    not-a-corpus ISSN re-checks the corpus through its issn_map row. When
    its journal later enters the corpus, run 3 resolves it — still
    without a single Portal request."""
    await _seed_flagged(db, UNKNOWN)
    await _seed_flagged(db, NOJOURNAL)

    def factory(**kwargs):
        # UNKNOWN is absent: the fake 404s (the Portal does not know it)
        return _CountingIssnClient({NOJOURNAL: _record("1000-9002")})

    monkeypatch.setattr(issn_portal, "IssnClient", factory)
    stats = await issn_portal.harvest_issn_portal(db)
    assert stats["unregistered"] == 1 and stats["not_a_corpus_journal"] == 1
    first_pass_gets = _CountingIssnClient.gets
    assert first_pass_gets > 0

    _CountingIssnClient.gets = 0
    stats = await issn_portal.harvest_issn_portal(db)
    assert _CountingIssnClient.gets == 0
    assert stats["skipped_known"] == 1  # the 404 verdict reused
    assert stats["not_a_corpus_journal"] == 1  # re-checked locally
    row = (await db.execute(select(DealJournal).where(DealJournal.issn == UNKNOWN))).scalar_one()
    assert row.needs_curation_reason == issn_portal.REASON_UNREGISTERED
    mapped = (await db.execute(select(IssnMap).where(IssnMap.issn == NOJOURNAL))).scalar_one()
    assert mapped.issn_l == "1000-9002"

    # The corpus grows: the flagged ISSN resolves locally.
    db.add(journal_factory("1000-9002"))
    await db.commit()
    stats = await issn_portal.harvest_issn_portal(db)
    assert _CountingIssnClient.gets == 0
    assert stats["resolved"] == 1
    row = (await db.execute(select(DealJournal).where(DealJournal.issn == NOJOURNAL))).scalar_one()
    assert (row.issn_l, row.needs_curation) == ("1000-9002", False)


@requires_db
async def test_portal_corpus_pass_maps_only_a_journal_the_corpus_has(db, monkeypatch):
    """The corpus backfill writes an issn_map row only for an ISSN-L that
    is a journal in the corpus: the journal's own key, or another stored
    journal. The ISSN-L the Portal gives for a journal the corpus lacks
    gets no row (3,918 rows pointed at nothing, 2026-12-22)."""
    db.add_all(
        [
            journal_factory("1000-2006"),  # the Portal answers its own key
            journal_factory("1000-2014"),  # the Portal answers 1000-2022, a corpus journal
            journal_factory("1000-2022"),
            journal_factory("1000-2979"),  # the Portal answers 1000-999X, no such journal
        ]
    )
    await db.commit()
    monkeypatch.setattr(
        issn_portal,
        "IssnClient",
        lambda **kwargs: _CountingIssnClient(
            {
                "1000-2006": _record("1000-2006"),
                "1000-2014": _record("1000-2022"),
                "1000-2979": _record("1000-999X"),
            }
        ),
    )

    stats = await issn_portal.harvest_issn_portal_corpus(db, only_unseen=True)

    assert (stats["resolved"], stats["not_in_corpus"]) == (2, 1)
    maps = dict((await db.execute(select(IssnMap.issn, IssnMap.issn_l))).all())
    assert maps == {"1000-2006": "1000-2006", "1000-2014": "1000-2022"}
