"""Alembic migration outcomes on a scratch database: head schema carries
the ON CONFLICT constraint names the harvest layer targets, base↔head
is reversible, and 0005 moves APC figures both ways. create_all (the
fixtures' schema source) is not authoritative for migrated deployments.
Replaces test_usage_migration.py and folds in test_schema_contract.py's
constraint assertion; the 0053 browse-marker test retired with the squash
of the migration history."""

import asyncio
import importlib.util
import json
import secrets
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import asyncpg
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import CheckConstraint, text
from sqlalchemy.ext.asyncio import create_async_engine

from conftest import ADMIN_URL, requires_db
from journal_browser.config import reset_settings_cache
from journal_browser.models import WORK_IDENTITY_UQ, Base

BACKEND_DIR = Path(__file__).resolve().parents[1]


async def _alembic(fn: Callable[..., None], rev: str) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    # env.py calls asyncio.run(); a worker thread has no running loop.
    await asyncio.to_thread(fn, cfg, rev)


@pytest.fixture
async def mig_db(monkeypatch):
    """A unique scratch database with JB_DATABASE_URL pointed at it."""
    name = f"journalbrowser_mig_{secrets.token_hex(3)}"
    url = f"postgresql+asyncpg://journal:journal@localhost:5433/{name}"
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{name}"')
    monkeypatch.setenv("JB_DATABASE_URL", url)
    reset_settings_cache()
    try:
        yield name, url
    finally:
        # Alembic's engines die inside asyncio.run worker threads; without
        # this the FORCE drop waits on their leaked connections.
        await admin.execute(
            f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            f" WHERE datname = '{name}' AND pid <> pg_backend_pid()"
        )
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()
        reset_settings_cache()


@requires_db
async def test_upgrade_head_down_base_up_head(mig_db):
    _name, url = mig_db
    await _alembic(command.upgrade, "head")

    engine_conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    rows = await engine_conn.fetch(
        "select conname from pg_constraint c join pg_class r on r.oid = c.conrelid "
        "where c.contype = 'u' and relname = 'work_identity'"
    )
    assert WORK_IDENTITY_UQ in {r["conname"] for r in rows}  # ON CONFLICT target exists
    await engine_conn.close()

    await _alembic(command.downgrade, "base")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    tables = await conn.fetch(
        "select tablename from pg_tables where schemaname = 'public' "
        "and tablename != 'alembic_version'"
    )
    assert tables == []  # base really is empty
    await conn.close()

    await _alembic(command.upgrade, "head")  # and the tree reinstalls cleanly


@requires_db
async def test_host_types_migration_up_and_one_step_down(mig_db):
    """0036 adds the host-typing columns with the class check, and
    downgrading to 0035 removes exactly them (the acceptance gate for the
    new columns)."""
    _name, url = mig_db
    await _alembic(command.upgrade, "head")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))

    rows = await conn.fetch(
        "select column_name from information_schema.columns"
        " where table_name = 'journals' and column_name like 'host_%'"
    )
    assert {r["column_name"] for r in rows} == {
        "host_ror_id",
        "host_ror_types",
        "host_wikidata_class",
    }
    await conn.execute(
        "insert into journals (issn_l, host_ror_id, host_ror_types, host_wikidata_class)"
        " values ('1111-1111', 'https://ror.org/01n002310', '[\"education\"]'::jsonb,"
        " 'learned_society')"
    )
    with pytest.raises(asyncpg.exceptions.CheckViolationError):
        await conn.execute(
            "insert into journals (issn_l, host_wikidata_class) values ('2222-2222', 'banana')"
        )
    await conn.close()

    await _alembic(command.downgrade, "0035_journal_scope_tags")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    rows = await conn.fetch(
        "select column_name from information_schema.columns"
        " where table_name = 'journals' and column_name like 'host_%'"
    )
    assert rows == []
    await conn.close()
    await _alembic(command.upgrade, "head")


@requires_db
async def test_server_default_timestamps_migration_up_and_down(mig_db):
    """0037 gives funder_ror_map.updated_at and openalex_publishers.fetched_at
    the now() default their models declare (0033 created the columns
    without it), and downgrading to 0036 drops exactly those defaults."""
    _name, url = mig_db
    defaults = (
        "select table_name || '.' || column_name, column_default"
        " from information_schema.columns where (table_name, column_name) in"
        " (('funder_ror_map', 'updated_at'), ('openalex_publishers', 'fetched_at'))"
    )
    await _alembic(command.upgrade, "head")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    await conn.execute(
        "insert into funder_ror_map (fundref, ror, name) values ('100009795', '04ad7pn51', 't')"
    )
    assert await conn.fetchval("select updated_at is not null from funder_ror_map")
    assert {r[0]: r[1] for r in await conn.fetch(defaults)} == {
        "funder_ror_map.updated_at": "now()",
        "openalex_publishers.fetched_at": "now()",
    }
    await conn.close()

    await _alembic(command.downgrade, "0036_journal_host_types")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    assert all(r["column_default"] is None for r in await conn.fetch(defaults))
    with pytest.raises(asyncpg.exceptions.NotNullViolationError):
        await conn.execute(
            "insert into funder_ror_map (fundref, ror, name) values ('100009796', '04ad7pn51', 't')"
        )
    await conn.close()
    await _alembic(command.upgrade, "head")


@requires_db
async def test_concurrent_index_migration_rebuilds_an_index_a_failed_build_left(
    mig_db,
):
    """0022 builds its indexes CONCURRENTLY while live traffic runs. A build
    that fails leaves an INVALID index and no version stamp, so the next
    deploy runs the migration again over the half-built set. It must
    rebuild that index; IF NOT EXISTS alone would keep it unusable."""
    _name, url = mig_db
    await _alembic(command.upgrade, "head")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        await conn.execute(
            "UPDATE pg_index SET indisvalid = false"
            " WHERE indexrelid = 'ix_journals_harvested_at'::regclass"
        )
        await conn.execute("UPDATE alembic_version SET version_num = '0021_journals_refresh_stamp'")
    finally:
        await conn.close()

    await _alembic(command.upgrade, "0022_query_indexes")  # the deploy's second attempt

    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        states = await conn.fetch(
            "SELECT i.indisvalid, i.indisready FROM pg_index i"
            " JOIN pg_class c ON c.oid = i.indexrelid"
            " WHERE c.relname LIKE 'ix_journals_%' OR c.relname LIKE 'ix_cited_facts_%'"
            " OR c.relname LIKE 'ix_ou_%' OR c.relname LIKE 'collab_%'"
        )
    finally:
        await conn.close()
    assert states and all(r["indisvalid"] and r["indisready"] for r in states)


@requires_db
async def test_apc_list_price_vs_paid_migration_round_trip(mig_db):
    """0005 splits each OpenAPC period by its stored figures, backfills the
    list price and the paid amount, and restores the old figures on the
    way down."""
    _name, url = mig_db
    await _alembic(command.upgrade, "0004_journal_listed_in")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))

    async def periods() -> dict[tuple[str, int], tuple]:
        """(issn_l, period) -> article count and euro figures."""
        rows = await conn.fetch(
            "select issn_l, period, article_count, euro_min, euro_max, euro_mean"
            " from journal_apc_aggregates order by 1, 2"
        )
        return {
            (r["issn_l"], r["period"]): (
                r["article_count"],
                *(
                    None if r[c] is None else float(r[c])
                    for c in ("euro_min", "euro_max", "euro_mean")
                ),
            )
            for r in rows
        }

    # Figures as the old build_aggregates wrote them: €0 articles count in
    # the lowest amount and the mean, rows without an amount in neither.
    # 0376-7388 2025 (Journal of Membrane Science): articles at €0 under a
    # deal or without an amount; 2024: 2000, 0, 3000.
    # 0034-4257 2024 (Remote Sensing of Environment): 22 paid, 1000..3000.
    old = {
        ("0376-7388", 2024): (3, 0.0, 3000.0, 1666.67),
        ("0376-7388", 2025): (4, 0.0, 0.0, 0.0),
        ("0034-4257", 2024): (22, 1000.0, 3000.0, 2000.0),
        ("0034-4257", 2025): (17, None, None, None),
    }
    for (issn_l, period), (count, lo, hi, mean) in old.items():
        await conn.execute(
            "insert into journal_apc_aggregates"
            " (issn_l, period, article_count, euro_min, euro_max, euro_mean)"
            " values ($1, $2, $3, $4, $5, $6)",
            issn_l,
            period,
            count,
            lo,
            hi,
            mean,
        )
    # The old rule put the newest period's highest amount on the journal,
    # so the deal-paid journal read €0.
    await conn.execute(
        "insert into journals (issn_l, apc_prices, latest_apc_euro) values ($1, $2, 0)",
        "0376-7388",
        json.dumps([{"price": 4890, "currency": "USD"}, {"price": 4460, "currency": "EUR"}]),
    )
    await conn.execute("insert into journals (issn_l, latest_apc_euro) values ('0034-4257', 3000)")
    assert await periods() == old

    await _alembic(command.upgrade, "0005_apc_list_price_vs_paid")

    assert await periods() == {
        # €0 next to paid articles: the mean and highest amount stay, the
        # lowest amount (€0) becomes unknown.
        ("0376-7388", 2024): (3, None, 3000.0, 1666.67),
        # Nothing paid: no euro figure at all.
        ("0376-7388", 2025): (4, None, None, None),
        ("0034-4257", 2024): (22, 1000.0, 3000.0, 2000.0),
        ("0034-4257", 2025): (17, None, None, None),
    }
    counts = {
        (r["issn_l"], r["period"]): (r["paid_count"], r["zero_count"])
        for r in await conn.fetch(
            "select issn_l, period, paid_count, zero_count from journal_apc_aggregates"
        )
    }
    # How many articles were €0 next to paid ones is not stored.
    assert counts == {
        ("0376-7388", 2024): (None, None),
        ("0376-7388", 2025): (0, None),
        ("0034-4257", 2024): (22, 0),
        ("0034-4257", 2025): (0, 0),
    }
    journals = {
        r["issn_l"]: r
        for r in await conn.fetch(
            "select issn_l, latest_apc_euro, latest_apc_period, list_price_source,"
            " list_price_currency, list_price_amount, list_price_euro from journals"
        )
    }
    membrane, remote = journals["0376-7388"], journals["0034-4257"]
    # The paid amount skips the €0 period; the list price comes from OpenAlex.
    assert (float(membrane["latest_apc_euro"]), membrane["latest_apc_period"]) == (1666.67, 2024)
    assert (
        membrane["list_price_source"],
        membrane["list_price_currency"],
        float(membrane["list_price_amount"]),
        float(membrane["list_price_euro"]),
    ) == ("openalex", "EUR", 4460.0, 4460.0)
    assert (float(remote["latest_apc_euro"]), remote["latest_apc_period"]) == (2000.0, 2024)
    assert remote["list_price_source"] is None

    # What the next OpenAPC ingest writes for the mixed period.
    await conn.execute(
        "update journal_apc_aggregates set paid_count = 2, zero_count = 1,"
        " euro_min = 2000, euro_mean = 2500 where issn_l = '0376-7388' and period = 2024"
    )
    await _alembic(command.downgrade, "0004_journal_listed_in")
    assert await periods() == old
    journals = {
        r["issn_l"]: r["latest_apc_euro"]
        for r in await conn.fetch("select issn_l, latest_apc_euro from journals")
    }
    assert journals == {"0376-7388": Decimal(0), "0034-4257": Decimal(3000)}
    columns = {
        r["column_name"]
        for r in await conn.fetch(
            "select column_name from information_schema.columns"
            " where table_schema = 'public' and table_name = 'journals'"
        )
    }
    assert not columns & {"latest_apc_period", "list_price_source", "list_price_euro"}
    await conn.close()
    await _alembic(command.upgrade, "head")


@requires_db
async def test_openalex_funder_ids_bare_up_and_prefixed_back(mig_db):
    """0006 leaves one bare row per OpenAlex funder id: a prefixed twin is
    dropped when the bare row exists and renamed otherwise. The downgrade
    puts a prefixed twin back next to every bare row."""
    _name, url = mig_db
    await _alembic(command.upgrade, "0005_apc_list_price_vs_paid")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    prefix = "https://openalex.org/"
    twins = "F4320320300"
    lone = "F4320320888"
    await conn.execute(
        "insert into openalex_funders (openalex_id, display_name) "
        "values ($1, 'fresh'), ($2, 'stale copy'), ($3, 'old form')",
        twins,
        prefix + twins,
        prefix + lone,
    )
    await conn.execute("insert into jisc_funders (id, name) values (1, 'A'), (2, 'B')")
    await conn.execute(
        "insert into funder_links (funder_id, source, source_id, via) values "
        "(1, 'openalex', $1, 'ror'), (1, 'openalex', $2, 'ror'), "
        "(2, 'openalex', $3, 'fundref')",
        twins,
        prefix + twins,
        prefix + lone,
    )
    await conn.close()

    await _alembic(command.upgrade, "head")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    funders = await conn.fetch(
        "select openalex_id, display_name from openalex_funders order by openalex_id"
    )
    assert [tuple(r.values()) for r in funders] == [(twins, "fresh"), (lone, "old form")]
    links = await conn.fetch(
        "select funder_id, source_id, via from funder_links order by funder_id"
    )
    assert [tuple(r.values()) for r in links] == [(1, twins, "ror"), (2, lone, "fundref")]
    await conn.close()

    await _alembic(command.downgrade, "0005_apc_list_price_vs_paid")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    funders = await conn.fetch(
        "select openalex_id, display_name from openalex_funders order by openalex_id"
    )
    assert [tuple(r.values()) for r in funders] == [
        (twins, "fresh"),
        (lone, "old form"),
        (prefix + twins, "fresh"),
        (prefix + lone, "old form"),
    ]
    links = await conn.fetch(
        "select funder_id, source_id from funder_links order by funder_id, source_id"
    )
    assert [tuple(r.values()) for r in links] == [
        (1, twins),
        (1, prefix + twins),
        (2, lone),
        (2, prefix + lone),
    ]
    await conn.close()

    await _alembic(command.upgrade, "head")  # and 0006 reruns cleanly

    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        idx_names = {
            row["indexname"]
            for row in await conn.fetch(
                "SELECT indexname FROM pg_indexes WHERE tablename IN "
                "('source_records', 'apc_evidence', 'authors')"
            )
        }
        assert "ix_source_records_harvest_run_id" in idx_names
        assert "ix_apc_evidence_source_record_id" in idx_names
        assert "ix_authors_name_fold_trgm" in idx_names
    finally:
        await conn.close()


@requires_db
async def test_limitations_seed_round_trip(mig_db):
    """0018 restores the 20 limitation codes the squash dropped: a filled
    database keeps its own rows on the way up, and downgrading past it
    removes exactly the 20 seeded codes."""
    spec = importlib.util.spec_from_file_location(
        "m0018_limitations_seed",
        BACKEND_DIR / "alembic/versions/0018_limitations_seed.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    codes = [row["code"] for row in module.MISSING_LIMITATIONS]
    _name, url = mig_db

    # A filled database: pre-squash history left every seeded code in place,
    # often with a locally edited hint.
    await _alembic(command.upgrade, "0017_journal_ingest_seq")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    await conn.execute(
        "insert into limitations (code, source, scope, hint, severity, url) values "
        "('corpus-cutoff', 'project', 'search.corpus', 'local edit kept', 'info', null)"
    )
    await conn.close()

    await _alembic(command.upgrade, "head")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        rows = await conn.fetch("select code, hint from limitations")
        assert len(rows) == 42  # 22 from earlier migrations + the 20 seeded codes
        hints = {r["code"]: r["hint"] for r in rows}
        assert set(hints) >= set(codes)
        assert hints["corpus-cutoff"] == "local edit kept"  # ON CONFLICT DO NOTHING
    finally:
        await conn.close()

    await _alembic(command.downgrade, "0017_journal_ingest_seq")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        left = {r["code"] for r in await conn.fetch("select code from limitations")}
        assert len(left) == 22  # the codes earlier migrations seed
        assert not (left & set(codes))  # downgrade removes exactly the 20 seeded codes
    finally:
        await conn.close()

    await _alembic(command.upgrade, "head")  # re-seeds cleanly


@requires_db
async def test_cited_works_round_trip(mig_db):
    """0019 creates the four cited-works tables and downgrading past it
    drops every one of them."""
    _name, url = mig_db
    await _alembic(command.upgrade, "head")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        tables = await conn.fetch("select tablename from pg_tables where schemaname = 'public'")
        names = {row["tablename"] for row in tables}
        assert {
            "citing_work_refs",
            "work_references",
            "cited_works",
            "cited_reference_facts",
        } <= names
    finally:
        await conn.close()

    await _alembic(command.downgrade, "0017_journal_ingest_seq")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        tables = await conn.fetch("select tablename from pg_tables where schemaname = 'public'")
        names = {row["tablename"] for row in tables}
        assert not names & {
            "citing_work_refs",
            "work_references",
            "cited_works",
            "cited_reference_facts",
        }
    finally:
        await conn.close()


@requires_db
async def test_0038_reconcile_schema_drift_round_trip(mig_db):
    """0038 enforces NOT NULL timestamps and cascade FKs and downgrades cleanly."""
    _name, url = mig_db
    await _alembic(command.upgrade, "head")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        nullables = {
            (r["table_name"], r["column_name"]): r["is_nullable"]
            for r in await conn.fetch(
                "SELECT table_name, column_name, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND ("
                "(table_name = 'doc_edits' AND column_name = 'updated_at') OR "
                "(table_name = 'feedback_items' AND "
                "column_name IN ('created_at', 'updated_at')) OR "
                "(table_name = 'status_changes' AND column_name = 'changed_at'))"
            )
        }
        assert all(v == "NO" for v in nullables.values()) and len(nullables) == 4
        fks = {
            r["conname"]
            for r in await conn.fetch(
                "SELECT conname FROM pg_constraint WHERE contype = 'f' "
                "AND connamespace = 'public'::regnamespace"
            )
        }
        assert {
            "fk_people_utwente_persons_institution_id",
            "fk_people_utwente_person_orgs_institution_id",
            "fk_pure_person_orgs_institution_id",
        } <= fks
    finally:
        await conn.close()

    await _alembic(command.downgrade, "0037_server_default_timestamps")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        fks = {
            r["conname"]
            for r in await conn.fetch(
                "SELECT conname FROM pg_constraint WHERE contype = 'f' "
                "AND connamespace = 'public'::regnamespace"
            )
        }
        assert not (
            {
                "fk_people_utwente_persons_institution_id",
                "fk_people_utwente_person_orgs_institution_id",
                "fk_pure_person_orgs_institution_id",
            }
            & fks
        )
    finally:
        await conn.close()

    await _alembic(command.upgrade, "head")


@requires_db
async def test_models_match_migrations_schema(mig_db):
    """Alembic head schema matches SQLAlchemy ORM models (excluding manual SQL indexes)."""
    _name, url = mig_db
    await _alembic(command.upgrade, "head")
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:

            def _cmp(sync_conn):
                mc = MigrationContext.configure(
                    sync_conn, opts={"compare_type": True, "compare_server_default": True}
                )
                return [
                    d
                    for d in compare_metadata(mc, Base.metadata)
                    if not (isinstance(d, tuple) and d[0] == "remove_index")
                ]

            diffs = await conn.run_sync(_cmp)
            assert diffs == []
            db_checks = set(
                (
                    await conn.execute(
                        text(
                            "SELECT conrelid::regclass::text, conname FROM pg_constraint "
                            "WHERE contype = 'c' AND connamespace = 'public'::regnamespace"
                        )
                    )
                ).all()
            )
            model_checks = {
                (t.name, c.name)
                for t in Base.metadata.tables.values()
                for c in t.constraints
                if isinstance(c, CheckConstraint) and c.name
            }
            assert db_checks == model_checks
    finally:
        await engine.dispose()


@requires_db
async def test_0047_openaire_enriched_null_pk_round_trip(mig_db):
    """0047 allows NULL source_pk miss sentinels; downgrade drops them and restores NOT NULL."""
    _name, url = mig_db
    await _alembic(command.upgrade, "head")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        nullable = await conn.fetchval(
            "SELECT is_nullable FROM information_schema.columns"
            " WHERE table_schema = 'public' AND table_name = 'openaire_enriched'"
            " AND column_name = 'source_pk'"
        )
        assert nullable == "YES"
        await conn.execute(
            "INSERT INTO openaire_enriched (doi, source_pk) VALUES ('10.9999/hit', 'oa-1'),"
            " ('10.9999/miss', NULL)"
        )
    finally:
        await conn.close()

    await _alembic(command.downgrade, "0046_openaire_links_fetched")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        nullable = await conn.fetchval(
            "SELECT is_nullable FROM information_schema.columns"
            " WHERE table_schema = 'public' AND table_name = 'openaire_enriched'"
            " AND column_name = 'source_pk'"
        )
        assert nullable == "NO"
        dois = [
            r["doi"] for r in await conn.fetch("SELECT doi FROM openaire_enriched ORDER BY doi")
        ]
        assert dois == ["10.9999/hit"]
    finally:
        await conn.close()

    await _alembic(command.upgrade, "head")


@requires_db
async def test_0055_hijacked_journal_issns_round_trip(mig_db):
    """0055 adds issns/original_issns text arrays, backfills from single-ISSN
    columns on upgrade, and drops both columns cleanly on downgrade."""
    _name, url = mig_db
    await _alembic(command.upgrade, "0054_cited_refs_source")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        await conn.execute(
            "INSERT INTO hijacked_journal_entries"
            " (load_seq, title, issn, original_issn) VALUES"
            " (0, 'With ISSN', '2097-1338', '1517-4492'),"
            " (1, 'Without ISSN', NULL, NULL)"
        )
    finally:
        await conn.close()

    await _alembic(command.upgrade, "head")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        rows = await conn.fetch(
            "SELECT load_seq, issn, issns, original_issn, original_issns"
            " FROM hijacked_journal_entries ORDER BY load_seq"
        )
        assert [(r["issn"], r["issns"], r["original_issn"], r["original_issns"]) for r in rows] == [
            ("2097-1338", ["2097-1338"], "1517-4492", ["1517-4492"]),
            (None, [], None, []),
        ]
    finally:
        await conn.close()

    await _alembic(command.downgrade, "0054_cited_refs_source")
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    try:
        cols = {
            r["column_name"]
            for r in await conn.fetch(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_schema = 'public' AND table_name = 'hijacked_journal_entries'"
            )
        }
        assert not (cols & {"issns", "original_issns"})
    finally:
        await conn.close()

    await _alembic(command.upgrade, "head")
