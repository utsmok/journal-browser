"""SQL statement inspection regression tests for explicit load_only, defer,
and column projections across active Journal, OpenalexWork, and MapperWork
query sites.

Each test captures the compiled SELECT statements executed against Postgres
via SQLAlchemy's ``before_cursor_execute`` hook and asserts that unused heavy
columns (``embedding``, ``search_vector``, ``authorships``, ``parent_works``,
``per_source``, etc.) are absent from the SELECT column list.
"""

import re
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

from bibliocanon.model import Pid
from sqlalchemy import event

from conftest import journal_factory, requires_db
from journal_browser.models import (
    MapperCitationEdge,
    MapperExpansion,
    MapperProject,
    MapperProjectPaper,
    MapperWork,
    OpenalexWork,
)
from journal_browser.routers.journals import _build_journal_detail, export_shortlist
from journal_browser.routers.mapper.platform import list_papers
from journal_browser.services import detail_enrichment
from journal_browser.services.mapper import (
    edges,
    expansion,
    projects,
    screening,
    vocabulary,
    works,
)


@contextmanager
def _capture_selects(db_engine):
    statements: list[str] = []

    def _on_execute(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(db_engine.sync_engine, "before_cursor_execute", _on_execute)
    try:
        yield statements
    finally:
        event.remove(db_engine.sync_engine, "before_cursor_execute", _on_execute)


def _select_clause(sql: str) -> str:
    """Return the SELECT column list portion of a SQL statement."""
    match = re.search(r"\sFROM\s", sql, re.IGNORECASE)
    assert match is not None, f"missing FROM clause in SQL: {sql}"
    return sql[: match.start()]


def _find_table_selects(statements: list[str], table_name: str) -> list[str]:
    return [
        _select_clause(s)
        for s in statements
        if f"FROM {table_name}" in s or f"JOIN {table_name}" in s
    ]


@requires_db
async def test_export_shortlist_selects_only_seven_journal_columns(
    db, db_engine, institution_factory
):
    inst = await institution_factory(code="ut")
    db.add(
        journal_factory(
            "1111-2222",
            publisher_name="Raw Press",
            publisher_canonical="Canon Press",
            homepage_url="https://example.org/j",
            doaj_homepage_url="https://doaj.org/j",
            issns=["1111-2222"],
        )
    )
    await db.commit()

    with _capture_selects(db_engine) as stmts:
        resp = await export_shortlist("1111-2222", "ris", db, inst)

    assert resp.status_code == 200
    journal_selects = _find_table_selects(stmts, "journals")
    assert journal_selects, f"expected SELECT from journals, got: {stmts}"
    sel = journal_selects[0]
    for col in (
        "journals.issn_l",
        "journals.title",
        "journals.issns",
        "journals.publisher_canonical",
        "journals.publisher_name",
        "journals.doaj_homepage_url",
        "journals.homepage_url",
    ):
        assert col in sel
    for forbidden in (
        "journals.embedding",
        "journals.search_vector",
        "journals.search_text",
        "journals.embedding_text_hash",
        "journals.jisc_policy",
        "journals.summary_stats",
        "journals.topics",
    ):
        assert forbidden not in sel


@requires_db
async def test_journal_detail_defers_search_and_embedding_blobs(db, db_engine, institution_factory):
    inst = await institution_factory(code="ut")
    db.add(journal_factory("1111-2222"))
    await db.commit()

    with _capture_selects(db_engine) as stmts:
        _epoch, detail = await _build_journal_detail(
            db, inst, "1111-2222", funder=None, year_range=None, include_gaps=False
        )

    assert detail is not None
    journal_selects = _find_table_selects(stmts, "journals")
    assert journal_selects
    sel = journal_selects[0]
    assert "journals.issn_l" in sel
    assert "journals.title" in sel
    for forbidden in (
        "journals.embedding",
        "journals.search_vector",
        "journals.search_text",
        "journals.embedding_text_hash",
    ):
        assert forbidden not in sel


@requires_db
async def test_store_by_doi_omits_authorships_and_parent_works(db, db_engine, institution_factory):
    inst = await institution_factory(code="ut")
    db.add(
        OpenalexWork(
            institution_id=inst.id,
            w_id="W1001",
            doi_normalized="10.1000/test.1",
            title="Test Work",
            year=2024,
            oa_status="gold",
            cited_by_count=7,
            fwci=1.5,
            is_retracted=False,
            work_type="article",
            authorships=[{"author": {"display_name": "Alice"}}],
            parent_works=[{"id": "W999"}],
        )
    )
    await db.commit()

    with _capture_selects(db_engine) as stmts:
        found = await detail_enrichment._store_by_doi(db, inst.id, ["10.1000/test.1"])

    assert "10.1000/test.1" in found
    oa_selects = _find_table_selects(stmts, "openalex_works")
    assert oa_selects
    sel = oa_selects[0]
    for col in (
        "openalex_works.institution_id",
        "openalex_works.w_id",
        "openalex_works.doi_normalized",
        "openalex_works.cited_by_count",
        "openalex_works.oa_status",
        "openalex_works.fwci",
        "openalex_works.is_retracted",
        "openalex_works.work_type",
    ):
        assert col in sel
    for forbidden in (
        "openalex_works.authorships",
        "openalex_works.parent_works",
        "openalex_works.title",
    ):
        assert forbidden not in sel


async def _seed_mapper_project(db) -> tuple[MapperProject, MapperWork, MapperWork]:
    project = MapperProject(
        id="proj_projection_test_0000000001",
        name="Projection Test",
        brief="test brief",
    )
    w1 = MapperWork(
        canonical_id="test:w1",
        doi="10.1000/m.1",
        openalex_id="W10001",
        title="First Paper",
        abstract="First abstract text",
        year=2024,
        type="article",
        venue="Test Venue",
        cited_by={"openalex": 5},
        sources=["openalex"],
        per_source={"openalex": {"raw": True}},
        embedding=[0.1] * 384,
        embedding_text_hash="hash1",
        tier="full",
    )
    w2 = MapperWork(
        canonical_id="test:w2",
        doi="10.1000/m.2",
        openalex_id="W10002",
        title="Citing Paper",
        abstract="Second abstract text",
        year=2025,
        type="article",
        venue="Test Venue",
        cited_by={"openalex": 2},
        sources=["openalex"],
        per_source={"openalex": {"raw": True}},
        embedding=[0.2] * 384,
        embedding_text_hash="hash2",
        tier="full",
    )
    db.add_all([project, w1, w2])
    await db.flush()
    db.add_all(
        [
            MapperProjectPaper(
                project_id=project.id,
                work_id=w1.id,
                state="core",
                round=0,
                provenance=[],
                updated_at=datetime.now(UTC),
            ),
            MapperProjectPaper(
                project_id=project.id,
                work_id=w2.id,
                state="candidate",
                round=1,
                provenance=[],
                updated_at=datetime.now(UTC),
            ),
        ]
    )
    await db.commit()
    return project, w1, w2


@requires_db
async def test_mapper_list_papers_and_projects_papers_default_projections(db, db_engine):
    project, _w1, _w2 = await _seed_mapper_project(db)

    with _capture_selects(db_engine) as stmts:
        out = await list_papers(project, db, state=None)

    assert len(out) == 2
    mw_selects = _find_table_selects(stmts, "mapper_works")
    assert mw_selects
    sel = mw_selects[0]
    for col in (
        "mapper_works.id",
        "mapper_works.title",
        "mapper_works.year",
        "mapper_works.type",
        "mapper_works.venue",
        "mapper_works.doi",
        "mapper_works.openalex_id",
        "mapper_works.cited_by",
        "mapper_works.sources",
        "mapper_works.is_retracted",
    ):
        assert col in sel
    for forbidden in (
        "mapper_works.embedding",
        "mapper_works.embedding_text_hash",
        "mapper_works.abstract",
        "mapper_works.topics",
        "mapper_works.authors",
        "mapper_works.referenced_openalex_ids",
        "mapper_works.related_openalex_ids",
        "mapper_works.per_source",
    ):
        assert forbidden not in sel

    with _capture_selects(db_engine) as default_stmts:
        pairs = await projects.papers(db, project.id)

    assert len(pairs) == 2
    default_sel = _find_table_selects(default_stmts, "mapper_works")[0]
    for forbidden in (
        "mapper_works.embedding",
        "mapper_works.embedding_text_hash",
        "mapper_works.per_source",
    ):
        assert forbidden not in default_sel


@requires_db
async def test_screening_vocabulary_expansion_edges_and_works_projections(db, db_engine):
    project, w1, w2 = await _seed_mapper_project(db)
    db.add(
        MapperCitationEdge(
            citing_id=w2.id,
            cited_id=w1.id,
            source="openalex",
            from_reference_list=False,
        )
    )
    db.add(
        MapperExpansion(
            work_id=w1.id,
            direction="citing",
            source="openalex",
            n_results=1,
            expanded_at=datetime.now(UTC),
        )
    )
    await db.commit()

    # 1. screening.items
    with _capture_selects(db_engine) as stmts:
        items = await screening.items(db, project.id)
    assert len(items) == 2
    sel = _find_table_selects(stmts, "mapper_works")[0]
    for col in (
        "mapper_works.id",
        "mapper_works.title",
        "mapper_works.abstract",
        "mapper_works.year",
        "mapper_works.venue",
        "mapper_works.doi",
        "mapper_works.openalex_id",
    ):
        assert col in sel
    for forbidden in (
        "mapper_works.embedding",
        "mapper_works.per_source",
        "mapper_works.authors",
        "mapper_works.topics",
    ):
        assert forbidden not in sel

    # 2. vocabulary._paper_texts
    with _capture_selects(db_engine) as stmts:
        texts = await vocabulary._paper_texts(db, project.id, ["core", "candidate"])
    assert len(texts) == 2
    sel = _find_table_selects(stmts, "mapper_works")[0]
    assert "mapper_works.title" in sel
    assert "mapper_works.abstract" in sel
    for forbidden in (
        "mapper_works.embedding",
        "mapper_works.per_source",
        "mapper_works.doi",
        "mapper_works.id",
    ):
        assert forbidden not in sel

    # 3. expansion._citing replay from stored edges
    with _capture_selects(db_engine) as stmts:
        entries, _rows, _stats = await expansion._citing(db, w1, page=1, filters=None)
    assert len(entries) == 1
    sel = _find_table_selects(stmts, "mapper_works")[0]
    assert "mapper_works.id" in sel
    assert "mapper_works.openalex_id" in sel
    assert "mapper_works.doi" in sel
    for forbidden in (
        "mapper_works.embedding",
        "mapper_works.per_source",
        "mapper_works.abstract",
        "mapper_works.title",
    ):
        assert forbidden not in sel

    # 4. edges._missing_row_ids
    fake_work = SimpleNamespace(
        identifiers=[Pid(scheme="doi", value="10.1000/m.2")],
        records={},
    )

    with _capture_selects(db_engine) as stmts:
        missing = await edges._missing_row_ids(db, [fake_work], known={w1.id})
    assert missing == {w2.id}
    sel = _find_table_selects(stmts, "mapper_works")[0]
    assert "mapper_works.id" in sel
    for forbidden in (
        "mapper_works.embedding",
        "mapper_works.title",
        "mapper_works.doi",
        "mapper_works.per_source",
    ):
        assert forbidden not in sel

    # 5. works._rows_for_pids, _find_conflicting_rows, and get_works
    with _capture_selects(db_engine) as stmts:
        await works._rows_for_pids(db, [Pid(scheme="doi", value="10.1000/m.1")])
    sel = _find_table_selects(stmts, "mapper_works")[0]
    assert "mapper_works.embedding" not in sel
    assert "mapper_works.embedding_text_hash" not in sel

    with _capture_selects(db_engine) as stmts:
        await works._find_conflicting_rows(db, {"doi": "10.1000/m.1"})
    sel = _find_table_selects(stmts, "mapper_works")[0]
    assert "mapper_works.embedding" not in sel
    assert "mapper_works.embedding_text_hash" not in sel

    with _capture_selects(db_engine) as stmts:
        await works.get_works(db, [w1.id, w2.id])
    sel = _find_table_selects(stmts, "mapper_works")[0]
    assert "mapper_works.embedding" not in sel
    assert "mapper_works.embedding_text_hash" not in sel

    with _capture_selects(db_engine) as stmts:
        loaded = await works.get_works(db, [w1.id], include_embedding=True)
    assert len(loaded) == 1
    sel = _find_table_selects(stmts, "mapper_works")[0]
    assert "mapper_works.embedding" in sel
