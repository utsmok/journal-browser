"""Parity and query-count regression tests for in-memory filtered similarity
and parallelized author profiles."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import event, or_, select

from conftest import journal_factory, requires_db
from journal_browser.models import (
    Author,
    AuthorOrcidEmployment,
    AuthorOrcidRecord,
    AuthorOrcidWork,
    AuthorWork,
    CacheEpoch,
    HarvestRun,
    Journal,
    JournalFlags,
    OpenairePerson,
    Work,
)
from journal_browser.services import authors as authors_service
from journal_browser.services import concurrency as concurrency_service
from journal_browser.services.neighbours import journal_neighbourhood
from journal_browser.services.search import base_query, semantic_index
from journal_browser.services.search.explain import explain_row
from journal_browser.services.search.similar import (
    SIMILAR_ALL_LIMIT,
    SIMILAR_FILTERED_LIMIT,
    SIMILAR_SCOPES,
    similar_journals,
)

DIM = 384


def _unit_vec(weights: dict[int, float]) -> list[float]:
    vec = [0.0] * DIM
    for idx, val in weights.items():
        vec[idx] = val
    norm = sum(v * v for v in vec) ** 0.5
    if norm > 0:
        vec = [v / norm for v in vec]
    return vec


async def _seed_similarity_corpus(db, institution_factory):
    """Seed journals exercising all, institution, deals, diamond, ties,
    zero-vector, and missing-embedding cases."""
    inst = await institution_factory(code="ut")
    if await db.scalar(select(CacheEpoch.id).where(CacheEpoch.id == 1)) is None:
        db.add(CacheEpoch(id=1))

    specs = [
        # Focus journal (hybrid, no deal)
        (
            "1000-0001",
            _unit_vec({0: 1.0}),
            {"is_oa": False, "topics": [{"display_name": "Optics"}]},
            {"works_count": 3, "deal_covered": False, "openaire_diamond": False},
        ),
        # Tie at distance 0: 1000-0002 (institution + deal) and 1000-0003 (diamond only)
        (
            "1000-0002",
            _unit_vec({0: 1.0}),
            {"is_oa": False, "topics": [{"display_name": "Optics"}]},
            {"works_count": 5, "deal_covered": True, "openaire_diamond": False},
        ),
        (
            "1000-0003",
            _unit_vec({0: 1.0}),
            {"is_oa": True, "is_in_doaj": True, "topics": [{"display_name": "Optics"}]},
            {"works_count": 0, "deal_covered": False, "openaire_diamond": True},
        ),
        # Near journal: institution only
        (
            "1000-0004",
            _unit_vec({0: 0.9, 1: 0.4}),
            {"is_oa": False},
            {"works_count": 2, "deal_covered": False, "openaire_diamond": False},
        ),
        # Medium journal: deals only
        (
            "1000-0005",
            _unit_vec({0: 0.7, 1: 0.7}),
            {"is_oa": False},
            {"works_count": 0, "deal_covered": True, "openaire_diamond": False},
        ),
        # Farther journal: diamond + institution
        (
            "1000-0006",
            _unit_vec({0: 0.5, 1: 0.85}),
            {"is_oa": True, "is_in_doaj": True},
            {"works_count": 1, "deal_covered": False, "openaire_diamond": True},
        ),
        # Orthogonal journal: general only
        (
            "1000-0007",
            _unit_vec({2: 1.0}),
            {"is_oa": False},
            {"works_count": 0, "deal_covered": False, "openaire_diamond": False},
        ),
        # Zero-vector journal (must be excluded from embedding results; falls back to topics)
        (
            "1000-0008",
            [0.0] * DIM,
            {"is_oa": False, "topics": [{"display_name": "Optics"}]},
            {"works_count": 4, "deal_covered": True, "openaire_diamond": False},
        ),
        # Missing-embedding journal (falls back to topics)
        (
            "1000-0009",
            None,
            {"is_oa": False, "topics": [{"display_name": "Optics"}]},
            {"works_count": 0, "deal_covered": False, "openaire_diamond": False},
        ),
    ]
    for issn, vec, jkw, fkw in specs:
        db.add(journal_factory(issn, embedding=vec, **jkw))
        db.add(
            JournalFlags(
                institution_id=inst.id,
                issn_l=issn,
                works_window_plus=20,
                **fkw,
            )
        )
    await db.commit()
    return inst


@requires_db
async def test_similar_journals_matches_pgvector_oracle_and_fallbacks(db, institution_factory):
    """In-memory similar_journals matches direct pgvector cosine ranking on
    all/institution/deals, including ties, why explanations, and zero/missing
    embedding fallbacks."""
    inst = await _seed_similarity_corpus(db, institution_factory)
    await semantic_index.reset()
    await semantic_index.clear_kept()

    actual = await similar_journals(db, "1000-0001", inst.id, inst_label="UT")
    assert actual is not None

    focus_vec = _unit_vec({0: 1.0})
    dist_col = Journal.embedding.cosine_distance(focus_vec).label("dist")
    oracle_cuts = {
        "institution": (lambda s: s.c.works > 0, SIMILAR_FILTERED_LIMIT),
        "deals": (lambda s: s.c.deal_covered.is_(True), SIMILAR_FILTERED_LIMIT),
        "all": (None, SIMILAR_ALL_LIMIT),
    }
    for key, (cond, limit) in oracle_cuts.items():
        subq = (
            base_query(institution_id=inst.id, active=True, vouched=True)
            .add_columns(dist_col)
            .where(
                Journal.issn_l != "1000-0001",
                Journal.embedding.is_not(None),
                Journal.issn_l != "1000-0008",  # zero-norm excluded
            )
            .subquery()
        )
        outer = select(subq).order_by(subq.c.dist.asc(), subq.c.issn_l.asc())
        if cond is not None:
            outer = outer.where(cond(subq))
        rows = (await db.execute(outer.limit(limit))).all()
        expected = []
        for row in rows:
            item = dict(row._mapping)
            item.pop("rank", None)
            item["similarity"] = round(1.0 - item.pop("dist"), 4)
            item["shared_topics"] = 0
            item["why"] = explain_row(
                item, similarity=item["similarity"], shared_topics=0, inst_label="UT"
            )
            expected.append(item)

        assert [i["issn_l"] for i in actual[key]] == [i["issn_l"] for i in expected]
        assert [i["similarity"] for i in actual[key]] == [i["similarity"] for i in expected]
        assert [i["why"] for i in actual[key]] == [i["why"] for i in expected]

    # Zero-vector and missing-embedding journals fall back to shared-topic ranking.
    for fallback_issn in ("1000-0008", "1000-0009"):
        fb = await similar_journals(db, fallback_issn, inst.id, inst_label="UT")
        assert fb is not None
        assert [i["issn_l"] for i in fb["all"]]
        assert all(i["shared_topics"] > 0 for i in fb["all"])


@requires_db
async def test_similar_journals_warm_query_count_and_no_hnsw(db, institution_factory):
    """When the corpus is warm, similar_journals executes zero hnsw.iterative_scan
    statements and at most 2 SQL queries (self lookup + 1 batched hydration)."""
    inst = await _seed_similarity_corpus(db, institution_factory)
    await semantic_index.reset()
    await semantic_index.clear_kept()
    # Warm the corpus once.
    await semantic_index.get_corpus(db, institution_id=inst.id, active=True, vouched=True)

    executed: list[str] = []
    conn = await db.connection()
    sync_conn = conn.sync_connection

    def _on_execute(_conn, _cursor, statement, _params, _context, _executemany):
        executed.append(statement)

    event.listen(sync_conn, "before_cursor_execute", _on_execute)
    try:
        res = await similar_journals(db, "1000-0001", inst.id, inst_label="UT")
    finally:
        event.remove(sync_conn, "before_cursor_execute", _on_execute)

    assert res is not None
    assert len(res["all"]) > 0
    assert not any("hnsw.iterative_scan" in sql for sql in executed)
    assert len(executed) <= 2, f"expected <= 2 SQL queries, got {len(executed)}: {executed}"


@requires_db
async def test_neighbours_requests_only_all_scope(db, institution_factory, monkeypatch):
    """journal_neighbourhood passes scopes=('all',) to similar_journals and
    only hydrates the 'all' scope."""
    inst = await _seed_similarity_corpus(db, institution_factory)
    await semantic_index.reset()
    await semantic_index.clear_kept()

    seen_scopes: list[Any] = []
    real_similar = similar_journals

    async def spy_similar(
        session, issn_l, institution_id, *, inst_label=None, scopes=SIMILAR_SCOPES
    ):
        seen_scopes.append(scopes)
        return await real_similar(
            session, issn_l, institution_id, inst_label=inst_label, scopes=scopes
        )

    from journal_browser.services import neighbours as neighbours_mod

    monkeypatch.setattr(neighbours_mod, "similar_journals", spy_similar)
    payload = await journal_neighbourhood(db, inst, "1000-0001")
    assert payload is not None
    assert seen_scopes == [("all",)]


@requires_db
async def test_author_similar_sections_parity_and_fallbacks(db, institution_factory):
    """_similar_sections matches direct pgvector cosine ranking across all,
    deals, diamond, and alternatives, and handles zero/missing embeddings."""
    inst = await _seed_similarity_corpus(db, institution_factory)
    await semantic_index.reset()
    await semantic_index.clear_kept()

    run = HarvestRun(
        source="pure",
        entity_type="works",
        institution_id=inst.id,
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    db.add(Author(institution_id=inst.id, pure_uuid="auth-1", name="Ada Test", confirmed=True))
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid="w-1",
            title="Optics Paper",
            norm_title="optics paper",
            year=2025,
            journal_issn_l="1000-0001",
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )
    await db.flush()
    db.add(
        AuthorWork(
            institution_id=inst.id,
            author_pure_uuid="auth-1",
            work_pure_uuid="w-1",
        )
    )
    await db.commit()

    journal_rows = await authors_service._author_journals(db, inst, "auth-1")
    embeddings = {"1000-0001": _unit_vec({0: 1.0})}
    similar, alternatives = await authors_service._similar_sections(
        db, inst.id, journal_rows, embeddings
    )

    # Compare against SQL pgvector oracle.
    dist_col = Journal.embedding.cosine_distance(_unit_vec({0: 1.0})).label("dist")
    subq = (
        base_query(institution_id=inst.id, active=True, vouched=True)
        .add_columns(dist_col)
        .where(
            Journal.embedding.is_not(None),
            Journal.issn_l.not_in(["1000-0001", "1000-0008"]),
        )
        .subquery()
    )
    for key, cond, limit in (
        ("all", None, authors_service.SIMILAR_ALL_LIMIT),
        ("deals", lambda c: c.deal_covered.is_(True), authors_service.SIMILAR_FILTERED_LIMIT),
        ("diamond", lambda c: c.oa_type == "diamond", authors_service.SIMILAR_FILTERED_LIMIT),
    ):
        q = select(subq).order_by(subq.c.dist.asc(), subq.c.issn_l.asc())
        if cond is not None:
            q = q.where(cond(subq.c))
        rows = (await db.execute(q.limit(limit))).all()
        assert [i["issn_l"] for i in similar[key]] == [r.issn_l for r in rows]
        assert [i["score"] for i in similar[key]] == [round(1.0 - r.dist, 4) for r in rows]

    alt_rows = (
        await db.execute(
            select(subq)
            .where(or_(subq.c.oa_type == "diamond", subq.c.deal_covered.is_(True)))
            .order_by(subq.c.dist.asc(), subq.c.issn_l.asc())
            .limit(authors_service.ALTERNATIVE_OPTIONS)
        )
    ).all()
    assert len(alternatives) == 1
    assert alternatives[0]["issn_l"] == "1000-0001"
    assert [o["issn_l"] for o in alternatives[0]["options"]] == [r.issn_l for r in alt_rows]
    assert [o["score"] for o in alternatives[0]["options"]] == [
        round(1.0 - r.dist, 4) for r in alt_rows
    ]

    # Zero-vector and missing-embedding fallbacks return empty sections.
    assert await authors_service._similar_sections(
        db, inst.id, journal_rows, {"1000-0001": [0.0] * DIM}
    ) == ({"all": [], "deals": [], "diamond": []}, [])
    assert await authors_service._similar_sections(db, inst.id, journal_rows, {}) == (
        {"all": [], "deals": [], "diamond": []},
        [],
    )


@requires_db
async def test_build_author_profile_query_regression_and_together(
    db, db_engine, institution_factory, monkeypatch
):
    """_build_author_profile issues zero hnsw.iterative_scan statements, runs
    only 1 journals query for topics+embeddings combined, and executes its
    independent read phases via together()."""
    from journal_browser import db as db_module

    inst = await _seed_similarity_corpus(db, institution_factory)
    await semantic_index.reset()
    await semantic_index.clear_kept()

    run = HarvestRun(
        source="pure",
        entity_type="works",
        institution_id=inst.id,
        config_fingerprint="test",
    )
    db.add(run)
    await db.flush()
    db.add(
        Author(
            institution_id=inst.id,
            pure_uuid="auth-2",
            name="Grace Test",
            orcid="0000-0002-1825-0097",
            confirmed=True,
        )
    )
    db.add(
        Work(
            institution_id=inst.id,
            pure_uuid="w-2",
            title="Photonics Study",
            norm_title="photonics study",
            year=2025,
            doi_normalized="10.1000/test-doi",
            oa_status="hybrid",
            journal_issn_l="1000-0001",
            first_seen_run=run.id,
            last_seen_run=run.id,
        )
    )
    await db.flush()
    db.add(
        AuthorWork(
            institution_id=inst.id,
            author_pure_uuid="auth-2",
            work_pure_uuid="w-2",
        )
    )
    db.add(
        AuthorOrcidRecord(
            institution_id=inst.id,
            author_pure_uuid="auth-2",
            orcid="0000-0002-1825-0097",
            status="ok",
            works_total=5,
            fetched_at=datetime.now(UTC),
        )
    )
    db.add(
        AuthorOrcidWork(
            institution_id=inst.id,
            author_pure_uuid="auth-2",
            work_pure_uuid="w-2",
            doi_normalized="10.1000/test-doi",
            orcid_put_code=101,
        )
    )
    db.add(
        AuthorOrcidEmployment(
            institution_id=inst.id,
            author_pure_uuid="auth-2",
            entry_index=0,
            org_name="University of Twente",
            start_date="2020-01-01",
        )
    )
    db.add(
        OpenairePerson(
            institution_id=inst.id,
            author_pure_uuid="auth-2",
            orcid="0000-0002-1825-0097",
            openaire_person_id="oa-person-1",
            display_name="Grace Test",
            payload={},
            fetched_at=datetime.now(UTC),
        )
    )
    await db.commit()

    # Warm corpus before measuring queries.
    await semantic_index.get_corpus(db, institution_id=inst.id, active=True, vouched=True)

    together_batches: list[int] = []
    real_together = concurrency_service.together

    async def spy_together(session, queries):
        together_batches.append(len(queries))
        return await real_together(session, queries)

    monkeypatch.setattr(authors_service, "together", spy_together)

    executed: list[str] = []
    engines = [db_engine.sync_engine]
    if db_module._inner_engine is not None and db_module._inner_engine is not db_engine:
        engines.append(db_module._inner_engine.sync_engine)

    def _on_execute(_conn, _cursor, statement, _params, _context, _executemany):
        executed.append(statement)

    for eng in engines:
        event.listen(eng, "before_cursor_execute", _on_execute)
    try:
        _epoch, bundle = await authors_service._build_author_profile(db, inst, "auth-2")
    finally:
        for eng in engines:
            event.remove(eng, "before_cursor_execute", _on_execute)

    assert bundle is not None
    assert bundle["author"]["orcid_evidence"] is not None
    assert bundle["author"]["orcid_evidence"]["works_matched"] == 1
    assert len(bundle["author"]["orcid_evidence"]["employments"]) == 1
    assert bundle["author"]["orcid_evidence"]["openaire_person"]["openaire_person_id"] == (
        "oa-person-1"
    )
    assert len(bundle["similar"]["all"]) > 0
    assert len(bundle["alternatives"]) == 1

    # Zero HNSW iterative scans across all connections.
    assert not any("hnsw.iterative_scan" in sql for sql in executed)

    # Topics and embeddings fetched in ONE combined direct query on journals
    # (excluding the batched base_query hydration subquery).
    journal_meta_queries = [
        sql
        for sql in executed
        if "FROM journals" in sql
        and "JOIN" not in sql
        and ("journals.topics" in sql or "journals.embedding" in sql)
    ]
    assert len(journal_meta_queries) == 1
    assert "journals.topics" in journal_meta_queries[0]
    assert "journals.embedding" in journal_meta_queries[0]

    # Independent read waves executed via together() (Wave 2 + Wave 3).
    assert len(together_batches) == 2
    assert together_batches[0] >= 8
    assert together_batches[1] >= 5

    # Standalone _orcid_evidence also uses together().
    together_batches.clear()
    ev = await authors_service._orcid_evidence(db, inst.id, "auth-2")
    assert ev is not None
    assert ev["works_matched"] == 1
    assert together_batches == [3]
