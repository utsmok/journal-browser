"""Migration 0039 (mapper tables) upgrades, downgrades, re-upgrades."""

import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy
from sqlalchemy.ext.asyncio import create_async_engine

ADMIN_URL = "postgresql+asyncpg://journal:journal@localhost:5433/postgres"
BASE_URL = "postgresql+asyncpg://journal:journal@localhost:5433"
MAPPER_TABLES = (
    "mapper_projects",
    "mapper_works",
    "mapper_citation_edges",
    "mapper_expansions",
    "mapper_requests",
    "mapper_project_papers",
    "mapper_project_events",
    "mapper_topic_links",
    "mapper_jobs",
    "mapper_artifacts",
)
_DB = f"journalbrowser_mapper_mig_{secrets.token_hex(3)}"


def _run(*args: str) -> None:
    env = dict(os.environ)
    env["JB_DATABASE_URL"] = f"postgresql+asyncpg://journal:journal@localhost:5433/{_DB}"
    env["JB_SKIP_EMBEDDING_WARMUP"] = "1"
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(Path(__file__).resolve().parents[2]),
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


async def _tables(url: str) -> set[str]:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                sqlalchemy.text("SELECT tablename FROM pg_tables WHERE schemaname='public'")
            )
            return {r[0] for r in rows}
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
async def _scratch_db():
    admin = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            await conn.execute(sqlalchemy.text(f'CREATE DATABASE "{_DB}"'))
        yield
        async with admin.connect() as conn:
            await conn.execute(
                sqlalchemy.text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
                    f" WHERE datname = '{_DB}' AND pid <> pg_backend_pid()"
                )
            )
            await conn.execute(sqlalchemy.text(f'DROP DATABASE IF EXISTS "{_DB}"'))
    finally:
        await admin.dispose()


@pytest.mark.usefixtures("_scratch_db")
async def test_mapper_migration_up_down_up() -> None:
    """0039 builds the mapper tables, 0038 drops them, head (later
    migrations included) restores everything."""
    url = f"{BASE_URL}/{_DB}"
    _run("upgrade", "0039_mapper")
    missing = [t for t in MAPPER_TABLES if t not in await _tables(url)]
    assert not missing, f"missing tables after upgrade 0039_mapper: {missing}"

    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            embedding = await conn.execute(
                sqlalchemy.text(
                    "SELECT data_type FROM information_schema.columns"
                    " WHERE table_name='mapper_works' AND column_name='embedding'"
                )
            )
            assert embedding.scalar() == "USER-DEFINED"  # pgvector VECTOR(384)
    finally:
        await engine.dispose()

    _run("downgrade", "0038_reconcile_schema_drift")
    survivors = [t for t in MAPPER_TABLES if t in await _tables(url)]
    assert not survivors, f"mapper tables survived downgrade 0038: {survivors}"

    _run("upgrade", "head")
    missing = [t for t in MAPPER_TABLES if t not in await _tables(url)]
    assert not missing
