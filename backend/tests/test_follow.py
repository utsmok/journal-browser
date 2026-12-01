"""harvest/follow.py: watermarks, paused steps, and the resumable sweep."""

from typing import cast

from bibliofabric.openalex import OpenAlexClient
from sqlalchemy import select

from conftest import journal_factory, requires_db
from journal_browser.harvest import openalex_journals
from journal_browser.harvest.follow import (
    PLAN_COMMAND_ENV,
    PLAN_STEP_ENV,
    checkpoint,
    follow_batches,
    pause,
    paused_steps,
    record_plan_pause,
    resolve,
    resume_point,
    step_status,
    watermark,
)
from journal_browser.models import Journal
from journal_browser.models.journals import JOURNALS_INGEST_SEQ


async def _stamped(db, *issn_ls: str) -> None:
    for issn_l in issn_ls:
        db.add(journal_factory(issn_l, ingest_seq=JOURNALS_INGEST_SEQ.next_value()))
        await db.flush()
    await db.commit()


@requires_db
async def test_follow_batches_reads_each_new_stamp_once(db):
    await _stamped(db, "0000-0001", "0000-0002", "0000-0003")
    first = [
        [row.issn_l for row in batch]
        async for batch in follow_batches(db, "step", [Journal.issn_l], batch=2)
    ]
    assert first == [["0000-0001", "0000-0002"], ["0000-0003"]]
    # Nothing new: no batch, and a later stamp is all the next run reads.
    assert [b async for b in follow_batches(db, "step", [Journal.issn_l], batch=2)] == []
    await _stamped(db, "0000-0004")
    later = [
        [row.issn_l for row in batch]
        async for batch in follow_batches(db, "step", [Journal.issn_l], batch=2)
    ]
    assert later == [["0000-0004"]]


@requires_db
async def test_follow_batches_stops_at_upto(db):
    await _stamped(db, "0000-0001", "0000-0002")
    cut = int(
        (
            await db.execute(select(Journal.ingest_seq).where(Journal.issn_l == "0000-0001"))
        ).scalar_one()
    )
    seen = [
        row.issn_l
        async for batch in follow_batches(db, "step", [Journal.issn_l], batch=10, upto=cut)
        for row in batch
    ]
    assert seen == ["0000-0001"]
    assert await watermark(db, "step") == cut


@requires_db
async def test_paused_step_lifecycle(db):
    await checkpoint(db, "journals", ["jobs/harvest_journals.py", "--sweep-all"], cursor="c1")
    await db.commit()
    assert await paused_steps(db) == []  # running, not paused
    resume = await resume_point(db, "journals")
    assert resume is not None and resume["cursor"] == "c1"

    await pause(db, "journals", ["jobs/harvest_journals.py", "--sweep-all"], cursor="c2")
    await db.commit()
    [(step, stats, _at)] = await paused_steps(db)
    assert (step, stats["cursor"]) == ("journals", "c2")

    await resolve(db, "journals")
    await db.commit()
    assert await step_status(db, "journals") == "completed"
    assert await resume_point(db, "journals") is None


@requires_db
async def test_record_plan_pause_keeps_the_step_checkpoint(db, monkeypatch):
    command = ["jobs/harvest_journals.py", "--sweep-all"]
    await checkpoint(db, "journals", command, cursor="c7")
    await db.commit()
    monkeypatch.setenv(PLAN_STEP_ENV, "journals")
    monkeypatch.setenv(PLAN_COMMAND_ENV, '["jobs/harvest_journals.py", "--sweep-all"]')

    await record_plan_pause("OpenAlex daily budget reserve (test)")

    db.expire_all()
    [(step, stats, _at)] = await paused_steps(db)
    assert step == "journals"
    assert stats["cursor"] == "c7"
    assert stats["command"] == command
    assert stats["reason"].startswith("OpenAlex daily budget reserve")


async def test_record_plan_pause_is_a_noop_outside_a_plan_step(monkeypatch):
    monkeypatch.delenv(PLAN_STEP_ENV, raising=False)
    await record_plan_pause("anything")  # no database access, no error


class _Source:
    """A parsed OpenAlex source as bibliofabric yields it."""

    def __init__(self, n: int, issn_l: str) -> None:
        self.payload = {
            "id": f"https://openalex.org/S{n}",
            "issn_l": issn_l,
            "display_name": f"J{n}",
        }

    def model_dump(self, mode: str) -> dict:
        return dict(self.payload)


class _Sources:
    """Cursor-paged sources: (cursor that fetches the page, items, next cursor)."""

    def __init__(self, pages) -> None:
        self.pages = pages
        self.cursors: list[str | None] = []

    async def iterate(self, *, page_size, cursor, on_page, on_error, failures):
        self.cursors.append(cursor)
        start = next(i for i, (c, _items, _nxt) in enumerate(self.pages) if c == cursor)
        for number, (_c, items, nxt) in enumerate(self.pages[start:]):
            for item in items:
                yield item
            await on_page(number, nxt)
            if nxt is None:
                return


class _Client:
    def __init__(self, sources: _Sources) -> None:
        self.sources = sources


@requires_db
async def test_sweep_pauses_at_the_reserve_and_resumes_from_its_cursor(db, monkeypatch):
    sources = _Sources(
        [
            (None, [_Source(1, "0043-1354"), _Source(2, "0028-0836")], "c1"),
            ("c1", [_Source(3, "0036-8075")], "c2"),
            ("c2", [_Source(4, "1476-4687")], None),
        ]
    )
    monkeypatch.setattr(openalex_journals, "require_openalex_key", lambda _stage: None)
    budget = iter([False])  # spent after the first page, fresh afterwards

    async def budget_ok(_stage, _stats=None):
        return next(budget, True)

    monkeypatch.setattr(openalex_journals, "openalex_budget_ok", budget_ok)

    client = cast(OpenAlexClient, _Client(sources))
    stats = await openalex_journals.sweep_all_sources(client, db, None)
    assert stats["openalex_reserve_stop"] == 1
    assert await step_status(db, "journals") == "paused"
    paused = await resume_point(db, "journals")
    assert paused is not None and paused["cursor"] == "c1"
    first = dict((await db.execute(select(Journal.issn_l, Journal.ingest_seq))).all())
    assert set(first) == {"0043-1354", "0028-0836"}

    await openalex_journals.sweep_all_sources(client, db, None)
    assert sources.cursors == [None, "c1"]
    assert await step_status(db, "journals") == "completed"
    after = dict((await db.execute(select(Journal.issn_l, Journal.ingest_seq))).all())
    assert set(after) == {"0043-1354", "0028-0836", "0036-8075", "1476-4687"}
    # The resumed pages carry later stamps, so the followers see only them.
    assert min(after["0036-8075"], after["1476-4687"]) > max(first.values())
