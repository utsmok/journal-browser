"""Regression tests for scripts/dump_db_schema.py."""

import asyncio
import importlib.util
from pathlib import Path

from tests.conftest import TEST_URL

ROOT = Path(__file__).resolve().parents[1]


def _load_dump():
    spec = importlib.util.spec_from_file_location(
        "dump_db_schema", ROOT / "scripts" / "dump_db_schema.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.dump


async def _dump_test_schema(db_engine) -> dict:
    dump = _load_dump()
    await db_engine.dispose()
    # dump() opens its own asyncpg connection, so it must not share the
    # pytest-asyncio loop that the SQLAlchemy engine's pool was built on.
    return await asyncio.to_thread(
        asyncio.run, dump(TEST_URL.replace("postgresql+asyncpg://", "postgresql://"))
    )


async def test_composite_foreign_keys_keep_their_column_pairs(db_engine):
    """information_schema joined on constraint_name alone pairs every local
    column with every referenced column, which turned each two-column key
    into four scrambled columns on the /data-pipeline page."""
    result = await _dump_test_schema(db_engine)

    tables = {table["name"]: table for table in result["tables"]}
    keys = {fk["name"]: fk for fk in tables["author_works"]["foreignKeys"]}
    author_fk = keys["author_works_institution_id_author_pure_uuid_fkey"]
    assert author_fk["columns"] == ["institution_id", "author_pure_uuid"]
    assert author_fk["toTable"] == "authors"
    assert author_fk["toColumns"] == ["institution_id", "pure_uuid"]
    work_fk = keys["author_works_institution_id_work_pure_uuid_fkey"]
    assert work_fk["columns"] == ["institution_id", "work_pure_uuid"]
    assert work_fk["toTable"] == "works"
    assert work_fk["toColumns"] == ["institution_id", "pure_uuid"]
    # The single-column key must not have grown duplicates either.
    plain = keys["author_works_institution_id_fkey"]
    assert plain["columns"] == ["institution_id"]
    assert plain["toColumns"] == ["id"]
    assert plain["onDelete"] == "CASCADE"


async def test_dump_lists_only_base_tables(db_engine):
    """Extension views such as pg_stat_statements live in public and were
    counted as domain tables. shortcut: the test database has no such
    extension, so this pins the base-table filter, not a live extension."""
    result = await _dump_test_schema(db_engine)

    names = [table["name"] for table in result["tables"]]
    assert "alembic_version" not in names
    assert not [name for name in names if name.startswith("pg_stat_")]
    assert all(table["kind"] == "table" for table in result["tables"])


async def test_primary_key_and_varchar_length_survive_the_catalog_query(db_engine):
    result = await _dump_test_schema(db_engine)

    journals = next(table for table in result["tables"] if table["name"] == "journals")
    assert journals["primaryKey"] == ["issn_l"]
    issn = next(column for column in journals["columns"] if column["name"] == "issn_l")
    assert issn["type"].startswith("varchar(")
    for table in result["tables"]:
        assert table["primaryKey"], f"{table['name']}: primary key missing"
        assert all(unique["name"] != f"{table['name']}_pkey" for unique in table["uniques"]), (
            f"{table['name']}: primary key reported as a unique constraint"
        )
